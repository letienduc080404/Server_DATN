"""2-way Cloud MQTT <-> ThingsBoard bridge (Telemetry, Shared Attributes & OTA Firmware).

Uses on-demand HTTP/short-lived requests to ThingsBoard instead of persistent
per-device MQTT sockets so ThingsBoard accurately tracks real device Active/Inactive state.
"""

import json
import os
import signal
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import paho.mqtt.client as mqtt


def get_env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def derive_topic_prefix(subscription_topic: str) -> str:
    """Extract '<prefix>' from '<prefix>/+/telemetry' (defaults to 'datn/letienduc029')."""
    parts = [p for p in subscription_topic.strip("/").split("/") if p]
    if "+" in parts:
        idx = parts.index("+")
        if idx > 0:
            return "/".join(parts[:idx])
    return "datn/letienduc029"


def http_request_bytes(
    base_url: str,
    path: str,
    token: str | None = None,
    method: str = "GET",
    body: bytes | None = None,
    content_type: str | None = "application/json",
    timeout: int = 10,
) -> bytes:
    """Execute an HTTP request against ThingsBoard and return raw response bytes."""
    url = f"{base_url.rstrip('/')}{path}"
    headers = {}
    if content_type:
        headers["Content-Type"] = content_type
    if token:
        headers["X-Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status >= 300:
            raise RuntimeError(f"Unexpected HTTP status {resp.status}")
        return resp.read()


def tb_request_json(
    base_url: str,
    path: str,
    token: str | None = None,
    method: str = "GET",
    body: dict | None = None,
    timeout: int = 10,
):
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    raw = http_request_bytes(base_url, path, token=token, method=method, body=payload, timeout=timeout)
    text = raw.decode("utf-8", errors="replace").strip()
    return json.loads(text) if text else {}


def mqtt_basic_publish_once(
    tb_host: str,
    tb_port: int,
    client_id: str,
    username: str,
    password: str,
    tb_topic: str,
    payload: bytes | str,
) -> None:
    """Short-lived MQTT Basic publish to ThingsBoard (disconnects immediately after PUBACK)."""
    done = threading.Event()
    err: list[str] = []

    cli = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=client_id or username,
    )
    cli.username_pw_set(username, password)

    def on_connect(c, ud, fl, rc, pr):
        if rc != 0:
            err.append(f"connect rc={rc}")
            done.set()
            return
        info = c.publish(tb_topic, payload=payload, qos=1)
        info.wait_for_publish(timeout=8)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            err.append(f"publish rc={info.rc}")
        c.disconnect()
        done.set()

    cli.on_connect = on_connect
    cli.connect(tb_host, tb_port, keepalive=30)
    cli.loop_start()
    try:
        if not done.wait(timeout=12):
            raise RuntimeError("MQTT Basic publish timeout")
        if err:
            raise RuntimeError(err[0])
    finally:
        cli.loop_stop()


class ThingsBoardSync:
    """Syncs connectivity, devices, and SHARED_SCOPE firmware metadata without marking devices active."""

    def __init__(
        self,
        tb_http_url: str,
        sysadmin_user: str,
        sysadmin_pass: str,
        cloud_mqtt_host: str,
        cloud_mqtt_port: int,
        sync_interval_sec: int,
        cloud_prefix: str,
        on_cloud_publish,
    ) -> None:
        self.tb_http_url = tb_http_url
        self.sysadmin_user = sysadmin_user
        self.sysadmin_pass = sysadmin_pass
        self.cloud_mqtt_host = cloud_mqtt_host
        self.cloud_mqtt_port = cloud_mqtt_port
        self.sync_interval_sec = max(10, sync_interval_sec)
        self.cloud_prefix = cloud_prefix
        self.on_cloud_publish = on_cloud_publish
        self._lock = threading.Lock()
        self._sync_lock = threading.Lock()
        self._registry: dict[str, dict] = {}
        self._fw_snapshots: dict[str, tuple] = {}
        self._connectivity_synced = False
        self._stop_event = threading.Event()

    def _login_sysadmin(self) -> str:
        res = tb_request_json(
            self.tb_http_url,
            "/api/auth/login",
            method="POST",
            body={"username": self.sysadmin_user, "password": self.sysadmin_pass},
        )
        return res["token"]

    def _sync_connectivity(self, sys_token: str) -> None:
        if self._connectivity_synced or not self.cloud_mqtt_host:
            return
        cfg = tb_request_json(self.tb_http_url, "/api/admin/settings/connectivity", token=sys_token)
        mqtt_cfg = cfg.setdefault("jsonValue", {}).setdefault("mqtt", {})
        target_port = str(self.cloud_mqtt_port)
        if (
            mqtt_cfg.get("enabled") is True
            and mqtt_cfg.get("host") == self.cloud_mqtt_host
            and str(mqtt_cfg.get("port")) == target_port
        ):
            self._connectivity_synced = True
            return

        mqtt_cfg["enabled"] = True
        mqtt_cfg["host"] = self.cloud_mqtt_host
        mqtt_cfg["port"] = target_port
        tb_request_json(
            self.tb_http_url,
            "/api/admin/settings",
            token=sys_token,
            method="POST",
            body=cfg,
        )
        self._connectivity_synced = True
        print(
            f"[SYNC] Updated ThingsBoard connectivity MQTT -> {self.cloud_mqtt_host}:{target_port}",
            flush=True,
        )

    def _check_firmware_updates(self, did: str, entry: dict, tenant_token: str) -> None:
        """Read SHARED_SCOPE via server admin API (does NOT mark device active) and notify on change."""
        try:
            attrs = tb_request_json(
                self.tb_http_url,
                f"/api/plugins/telemetry/DEVICE/{did}/values/attributes/SHARED_SCOPE",
                token=tenant_token,
            )
        except Exception:
            return

        if not isinstance(attrs, list):
            return

        shared_map = {item.get("key"): item.get("value") for item in attrs if isinstance(item, dict) and item.get("key")}
        fw_title = shared_map.get("fw_title") or ""
        fw_version = shared_map.get("fw_version") or ""
        fw_size = shared_map.get("fw_size")
        fw_checksum = shared_map.get("fw_checksum")
        fw_algo = shared_map.get("fw_checksum_algorithm")

        entry["fw_title"] = fw_title
        entry["fw_version"] = fw_version

        snap = (fw_title, fw_version, fw_size, fw_checksum, fw_algo)
        prev = self._fw_snapshots.get(did)
        self._fw_snapshots[did] = snap

        if prev is not None and snap != prev and fw_title and fw_version:
            payload = {
                "fw_title": fw_title,
                "fw_version": fw_version,
                "fw_size": fw_size,
                "fw_checksum": fw_checksum,
                "fw_checksum_algorithm": fw_algo,
            }
            cloud_topic = f"{self.cloud_prefix}/{entry['primary_key']}/attributes"
            self.on_cloud_publish(cloud_topic, json.dumps(payload), qos=1)
            print(
                f"[OTA READY -> SIM] '{entry['name']}' {fw_title} v{fw_version} -> {cloud_topic}",
                flush=True,
            )

    def sync_once(self) -> int:
        if not self.sysadmin_user or not self.sysadmin_pass:
            return 0

        with self._sync_lock:
            sys_token = self._login_sysadmin()
            self._sync_connectivity(sys_token)

            new_registry: dict[str, dict] = {}
            device_ids: set[str] = set()
            tenants = tb_request_json(
                self.tb_http_url, "/api/tenants?pageSize=50&page=0", token=sys_token
            ).get("data", [])

            for tenant in tenants:
                tid = tenant.get("id", {}).get("id")
                if not tid:
                    continue
                users = tb_request_json(
                    self.tb_http_url, f"/api/tenant/{tid}/users?pageSize=20&page=0", token=sys_token
                ).get("data", [])
                admin_user = next((u for u in users if u.get("authority") == "TENANT_ADMIN"), None)
                if not admin_user:
                    continue

                uid = admin_user["id"]["id"]
                tenant_token = tb_request_json(
                    self.tb_http_url, f"/api/user/{uid}/token", token=sys_token
                )["token"]

                devices = tb_request_json(
                    self.tb_http_url, "/api/tenant/devices?pageSize=100&page=0", token=tenant_token
                ).get("data", [])

                for dev in devices:
                    did = dev.get("id", {}).get("id")
                    name = (dev.get("name") or "").strip()
                    if not did:
                        continue
                    cred = tb_request_json(
                        self.tb_http_url, f"/api/device/{did}/credentials", token=tenant_token
                    )
                    ctype = cred.get("credentialsType")
                    cid = (cred.get("credentialsId") or "").strip()
                    cval = cred.get("credentialsValue") or ""

                    entry = None
                    if ctype == "ACCESS_TOKEN" and cid:
                        entry = {
                            "device_id": did,
                            "mode": "ACCESS_TOKEN",
                            "token": cid,
                            "primary_key": cid,
                            "name": name,
                            "fw_title": "",
                            "fw_version": "",
                        }
                        device_ids.add(did)
                        new_registry[cid] = entry
                        if name:
                            new_registry.setdefault(name, entry)
                    elif ctype == "MQTT_BASIC" and cval:
                        try:
                            basic = json.loads(cval)
                        except json.JSONDecodeError:
                            continue
                        user_name = (basic.get("userName") or "").strip()
                        password = basic.get("password") or ""
                        client_id = (basic.get("clientId") or user_name).strip()
                        if user_name:
                            entry = {
                                "device_id": did,
                                "mode": "MQTT_BASIC",
                                "client_id": client_id,
                                "username": user_name,
                                "password": password,
                                "primary_key": user_name,
                                "name": name,
                                "fw_title": "",
                                "fw_version": "",
                            }
                            device_ids.add(did)
                            new_registry[user_name] = entry
                            if client_id:
                                new_registry.setdefault(client_id, entry)
                            if name:
                                new_registry.setdefault(name, entry)

                    if entry is not None:
                        self._check_firmware_updates(did, entry, tenant_token)

            with self._lock:
                changed = set(new_registry.keys()) != set(self._registry.keys())
                self._registry = new_registry

            if changed:
                print(
                    f"[SYNC] Synced {len(device_ids)} device(s) from ThingsBoard DB ({len(new_registry)} lookup keys)",
                    flush=True,
                )
            return len(device_ids)

    def resolve_device(self, key: str) -> dict | None:
        with self._lock:
            found = self._registry.get(key)
        if found is not None:
            return found
        try:
            self.sync_once()
        except Exception:
            return None
        with self._lock:
            return self._registry.get(key)

    def start_background(self) -> None:
        def worker():
            while not self._stop_event.is_set():
                try:
                    self.sync_once()
                    wait_sec = self.sync_interval_sec
                except Exception as exc:
                    print(f"[SYNC] Waiting for ThingsBoard API ({exc}), retrying in 10s...", flush=True)
                    wait_sec = 10
                self._stop_event.wait(wait_sec)

        t = threading.Thread(target=worker, name="tb-sync", daemon=True)
        t.start()

    def stop(self) -> None:
        self._stop_event.set()


def main() -> int:
    broker_host = os.getenv("CLOUD_MQTT_HOST", "broker.emqx.io").strip()
    broker_port = int(os.getenv("CLOUD_MQTT_PORT", "1883"))
    broker_user = os.getenv("CLOUD_MQTT_USERNAME", "").strip()
    broker_pass = os.getenv("CLOUD_MQTT_PASSWORD", "")
    use_tls = get_env_bool("CLOUD_MQTT_TLS", False)
    sub_topic = os.getenv("CLOUD_MQTT_TOPIC", "datn/letienduc029/+/telemetry").strip()
    cloud_prefix = derive_topic_prefix(sub_topic)

    tb_http_url = os.getenv("TB_HTTP_URL", "http://thingsboard:9090").strip()
    default_token = os.getenv("TB_DEFAULT_DEVICE_TOKEN", "A1_TEST_TOKEN").strip()

    tb_mqtt_host = os.getenv("TB_MQTT_HOST", "thingsboard").strip()
    tb_mqtt_port = int(os.getenv("TB_MQTT_PORT_INTERNAL", "1883"))

    sysadmin_user = os.getenv("TB_SYSADMIN_USER", "sysadmin@thingsboard.org").strip()
    sysadmin_pass = os.getenv("TB_SYSADMIN_PASS", "sysadmin")
    sync_interval = int(os.getenv("TB_SYNC_INTERVAL_SEC", "30"))

    client_id = f"tb-bridge-{os.getpid()}"
    cloud_client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=client_id,
    )

    if broker_user:
        cloud_client.username_pw_set(broker_user, broker_pass)
    if use_tls:
        cloud_client.tls_set(cert_reqs=ssl.CERT_REQUIRED)

    def publish_to_cloud(topic: str, payload: bytes | str, qos: int = 1) -> None:
        if cloud_client.is_connected():
            cloud_client.publish(topic, payload=payload, qos=qos)

    sync_client = ThingsBoardSync(
        tb_http_url=tb_http_url,
        sysadmin_user=sysadmin_user,
        sysadmin_pass=sysadmin_pass,
        cloud_mqtt_host=broker_host,
        cloud_mqtt_port=broker_port,
        sync_interval_sec=sync_interval,
        cloud_prefix=cloud_prefix,
        on_cloud_publish=publish_to_cloud,
    )
    sync_client.start_background()

    if not broker_host:
        print("[BRIDGE] CLOUD_MQTT_HOST is empty; bridge is idle.", flush=True)
        while True:
            time.sleep(60)

    cloud_subs = [
        f"{cloud_prefix}/+/telemetry",
        f"{cloud_prefix}/+/attributes",
        f"{cloud_prefix}/+/attributes/request/+",
        f"{cloud_prefix}/+/fw/request/+/chunk/+",
    ]

    print(
        f"[BRIDGE] Starting 2-way Cloud MQTT <-> ThingsBoard bridge (on-demand HTTP/MQTT)\n"
        f"         Cloud Broker : {broker_host}:{broker_port} (TLS={use_tls})\n"
        f"         Topic Prefix : {cloud_prefix}\n"
        f"         ThingsBoard  : {tb_http_url}",
        flush=True,
    )

    def on_connect(cli, userdata, flags, reason_code, properties):
        if reason_code == 0:
            print(f"[BRIDGE] Connected to {broker_host}:{broker_port}", flush=True)
            for t in cloud_subs:
                cli.subscribe(t, qos=1)
                print(f"[BRIDGE] Subscribed to '{t}'", flush=True)
        else:
            print(f"[BRIDGE] Connect failed: reason_code={reason_code}", flush=True)

    def on_disconnect(cli, userdata, disconnect_flags, reason_code, properties):
        print(f"[BRIDGE] Disconnected (reason_code={reason_code}), reconnecting...", flush=True)

    def handle_attributes_request(key: str, resolved: dict | None, req_id: str, payload_bytes: bytes) -> None:
        if not resolved or resolved["mode"] != "ACCESS_TOKEN":
            print(f"[WARN] HTTP attributes/request requires ACCESS_TOKEN device (key={key})", flush=True)
            return

        query_params = {}
        try:
            req_json = json.loads(payload_bytes.decode("utf-8", errors="replace") or "{}")
            if req_json.get("sharedKeys"):
                query_params["sharedKeys"] = str(req_json["sharedKeys"])
            if req_json.get("clientKeys"):
                query_params["clientKeys"] = str(req_json["clientKeys"])
        except json.JSONDecodeError:
            pass

        qs = f"?{urllib.parse.urlencode(query_params)}" if query_params else ""
        resp_bytes = http_request_bytes(
            tb_http_url,
            f"/api/v1/{resolved['token']}/attributes{qs}",
            method="GET",
        )
        out_topic = f"{cloud_prefix}/{key}/attributes/response/{req_id}"
        publish_to_cloud(out_topic, resp_bytes, qos=1)
        print(f"[ATTR -> SIM] '{resolved['name']}' -> {out_topic} ({len(resp_bytes)} bytes)", flush=True)

    def handle_fw_chunk_request(key: str, resolved: dict | None, req_id: str, chunk_idx: str, payload_bytes: bytes) -> None:
        if not resolved or resolved["mode"] != "ACCESS_TOKEN":
            print(f"[WARN] HTTP fw/request requires ACCESS_TOKEN device (key={key})", flush=True)
            return

        fw_title = resolved.get("fw_title") or ""
        fw_version = resolved.get("fw_version") or ""
        if not fw_title or not fw_version:
            attr_bytes = http_request_bytes(
                tb_http_url,
                f"/api/v1/{resolved['token']}/attributes?sharedKeys=fw_title,fw_version",
                method="GET",
            )
            shared = json.loads(attr_bytes.decode("utf-8", errors="replace") or "{}").get("shared", {})
            fw_title = shared.get("fw_title") or ""
            fw_version = shared.get("fw_version") or ""

        if not fw_title or not fw_version:
            print(f"[WARN] No firmware assigned to '{resolved['name']}'", flush=True)
            return

        chunk_size = payload_bytes.decode("utf-8", errors="replace").strip() or "1024"
        qs = urllib.parse.urlencode({
            "title": fw_title,
            "version": fw_version,
            "size": chunk_size,
            "chunk": chunk_idx,
        })
        chunk_bytes = http_request_bytes(
            tb_http_url,
            f"/api/v1/{resolved['token']}/firmware?{qs}",
            method="GET",
            content_type=None,
            timeout=20,
        )
        out_topic = f"{cloud_prefix}/{key}/fw/response/{req_id}/chunk/{chunk_idx}"
        publish_to_cloud(out_topic, chunk_bytes, qos=1)
        print(
            f"[FW CHUNK -> SIM] '{resolved['name']}' chunk={chunk_idx} ({len(chunk_bytes)} bytes) -> {out_topic}",
            flush=True,
        )

    def on_message(cli, userdata, msg):
        prefix_slash = cloud_prefix + "/"
        if not msg.topic.startswith(prefix_slash):
            return
        rest = msg.topic[len(prefix_slash):]
        parts = rest.split("/", 1)
        if len(parts) < 2:
            return
        key, sub_path = parts[0].strip(), parts[1].strip()
        if not key:
            key = default_token

        resolved = sync_client.resolve_device(key)

        try:
            if sub_path == "telemetry":
                raw_payload = msg.payload.decode("utf-8", errors="replace").strip()
                json.loads(raw_payload)
                if resolved and resolved["mode"] == "MQTT_BASIC":
                    mqtt_basic_publish_once(
                        tb_mqtt_host,
                        tb_mqtt_port,
                        resolved["client_id"],
                        resolved["username"],
                        resolved["password"],
                        "v1/devices/me/telemetry",
                        raw_payload,
                    )
                    print(f"[OK] {msg.topic} -> ThingsBoard MQTT Basic '{resolved['name']}'", flush=True)
                    return

                token = resolved["token"] if resolved else key
                http_request_bytes(tb_http_url, f"/api/v1/{token}/telemetry", method="POST", body=raw_payload.encode("utf-8"))
                label = resolved["name"] if resolved else token
                print(f"[OK] {msg.topic} -> ThingsBoard device '{label}' ({len(raw_payload)} bytes)", flush=True)
                return

            if sub_path == "attributes":
                raw_payload = msg.payload.decode("utf-8", errors="replace").strip()
                json.loads(raw_payload)
                if resolved and resolved["mode"] == "MQTT_BASIC":
                    mqtt_basic_publish_once(
                        tb_mqtt_host,
                        tb_mqtt_port,
                        resolved["client_id"],
                        resolved["username"],
                        resolved["password"],
                        "v1/devices/me/attributes",
                        raw_payload,
                    )
                else:
                    token = resolved["token"] if resolved else key
                    http_request_bytes(tb_http_url, f"/api/v1/{token}/attributes", method="POST", body=raw_payload.encode("utf-8"))
                print(f"[SIM -> ATTR] '{resolved['name'] if resolved else key}'", flush=True)
                return

            if sub_path.startswith("attributes/request/"):
                req_id = sub_path[len("attributes/request/"):].strip()
                handle_attributes_request(key, resolved, req_id, msg.payload)
                return

            if sub_path.startswith("fw/request/"):
                fw_parts = sub_path.split("/")
                # fw/request/<req_id>/chunk/<chunk_idx>
                if len(fw_parts) == 5 and fw_parts[3] == "chunk":
                    handle_fw_chunk_request(key, resolved, fw_parts[2], fw_parts[4], msg.payload)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            print(f"[ERR] ThingsBoard HTTP {exc.code} on '{msg.topic}': {body}", flush=True)
        except Exception as exc:
            print(f"[ERR] Failed handling '{msg.topic}': {exc}", flush=True)

    cloud_client.on_connect = on_connect
    cloud_client.on_disconnect = on_disconnect
    cloud_client.on_message = on_message
    cloud_client.reconnect_delay_set(min_delay=2, max_delay=30)

    def handle_signal(signum, frame):
        print("[BRIDGE] Shutting down...", flush=True)
        sync_client.stop()
        cloud_client.disconnect()
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    while True:
        try:
            cloud_client.connect(broker_host, broker_port, keepalive=60)
            cloud_client.loop_forever()
        except Exception as exc:
            print(f"[ERR] MQTT connection error: {exc}. Retrying in 5s...", flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
