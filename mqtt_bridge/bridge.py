"""Cloud MQTT -> ThingsBoard bridge with automatic ThingsBoard DB & connectivity sync."""

import json
import os
import signal
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request

import paho.mqtt.client as mqtt


def get_env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def extract_device_key(subscription_topic: str, actual_topic: str, default_key: str) -> str:
    """Extract device key (token, name, or MQTT username) from '+' wildcard segment."""
    sub_parts = subscription_topic.split("/")
    act_parts = actual_topic.split("/")
    if "+" in sub_parts and len(sub_parts) == len(act_parts):
        idx = sub_parts.index("+")
        candidate = act_parts[idx].strip()
        if candidate:
            return candidate
    return default_key


def tb_request_json(
    base_url: str,
    path: str,
    token: str | None = None,
    method: str = "GET",
    body: dict | None = None,
    timeout: int = 10,
) -> dict:
    """Execute a JSON HTTP request against the ThingsBoard REST API."""
    url = f"{base_url.rstrip('/')}{path}"
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw else {}


def post_telemetry_http(tb_http_url: str, device_token: str, payload_bytes: bytes) -> None:
    """Forward JSON telemetry payload to ThingsBoard HTTP Device API (Access Token mode)."""
    url = f"{tb_http_url.rstrip('/')}/api/v1/{device_token}/telemetry"
    req = urllib.request.Request(
        url,
        data=payload_bytes,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        if resp.status >= 300:
            raise RuntimeError(f"Unexpected HTTP status {resp.status}")


class ThingsBoardMqttSink:
    """Persistent MQTT client forwarding telemetry to ThingsBoard using MQTT Basic credentials."""

    def __init__(self, host: str, port: int, client_id: str, username: str, password: str) -> None:
        self.host = host
        self.port = port
        self.client_id = client_id
        self.client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
        )
        self.client.username_pw_set(username, password)
        self.client.reconnect_delay_set(min_delay=2, max_delay=20)
        self._ready = threading.Event()
        self.connected = False

        def on_connect(cli, userdata, flags, reason_code, properties):
            self.connected = reason_code == 0
            if self.connected:
                self._ready.set()
                print(f"[TB-MQTT] Connected to {self.host}:{self.port} (client_id={client_id})", flush=True)
            else:
                print(f"[TB-MQTT] Connect failed: reason_code={reason_code}", flush=True)

        def on_disconnect(cli, userdata, disconnect_flags, reason_code, properties):
            self.connected = False
            self._ready.clear()
            print(f"[TB-MQTT] Disconnected (reason_code={reason_code})", flush=True)

        self.client.on_connect = on_connect
        self.client.on_disconnect = on_disconnect

    def start(self) -> None:
        self.client.connect_async(self.host, self.port, keepalive=60)
        self.client.loop_start()

    def stop(self) -> None:
        self.client.loop_stop()
        self.client.disconnect()

    def publish_telemetry(self, payload: str) -> None:
        if not self._ready.wait(timeout=8):
            raise RuntimeError("ThingsBoard MQTT sink timed out waiting to connect")
        info = self.client.publish("v1/devices/me/telemetry", payload=payload, qos=1)
        info.wait_for_publish(timeout=10)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"MQTT publish failed with rc={info.rc}")


class MqttSinkPool:
    """Manages cached ThingsBoardMqttSink instances for MQTT Basic devices."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self._sinks: dict[tuple[str, str], ThingsBoardMqttSink] = {}
        self._lock = threading.Lock()

    def publish(self, client_id: str, username: str, password: str, payload: str) -> None:
        key = (client_id or username, username)
        with self._lock:
            sink = self._sinks.get(key)
            if sink is None:
                sink = ThingsBoardMqttSink(self.host, self.port, key[0], username, password)
                sink.start()
                self._sinks[key] = sink
        sink.publish_telemetry(payload)

    def stop_all(self) -> None:
        with self._lock:
            for sink in self._sinks.values():
                try:
                    sink.stop()
                except Exception:
                    pass
            self._sinks.clear()


class ThingsBoardSync:
    """Synchronizes ThingsBoard connectivity settings and device credentials from DB via REST API."""

    def __init__(
        self,
        tb_http_url: str,
        sysadmin_user: str,
        sysadmin_pass: str,
        cloud_mqtt_host: str,
        cloud_mqtt_port: int,
        sync_interval_sec: int,
    ) -> None:
        self.tb_http_url = tb_http_url
        self.sysadmin_user = sysadmin_user
        self.sysadmin_pass = sysadmin_pass
        self.cloud_mqtt_host = cloud_mqtt_host
        self.cloud_mqtt_port = cloud_mqtt_port
        self.sync_interval_sec = max(10, sync_interval_sec)
        self._lock = threading.Lock()
        self._sync_lock = threading.Lock()
        self._registry: dict[str, dict] = {}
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

    def sync_once(self) -> int:
        if not self.sysadmin_user or not self.sysadmin_pass:
            return 0

        with self._sync_lock:
            sys_token = self._login_sysadmin()
            self._sync_connectivity(sys_token)

            new_registry: dict[str, dict] = {}
            tenants = tb_request_json(
                self.tb_http_url, "/api/tenants?pageSize=50&page=0", token=sys_token
            ).get("data", [])

            device_count = 0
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

                    if ctype == "ACCESS_TOKEN" and cid:
                        entry = {"mode": "ACCESS_TOKEN", "token": cid, "name": name}
                        new_registry[cid] = entry
                        if name:
                            new_registry.setdefault(name, entry)
                        device_count += 1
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
                                "mode": "MQTT_BASIC",
                                "client_id": client_id,
                                "username": user_name,
                                "password": password,
                                "name": name,
                            }
                            new_registry[user_name] = entry
                            if client_id:
                                new_registry.setdefault(client_id, entry)
                            if name:
                                new_registry.setdefault(name, entry)
                            device_count += 1

            with self._lock:
                changed = new_registry != self._registry
                self._registry = new_registry

            if changed:
                print(
                    f"[SYNC] Synced {device_count} device(s) from ThingsBoard DB ({len(new_registry)} lookup keys)",
                    flush=True,
                )
            return device_count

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

    tb_http_url = os.getenv("TB_HTTP_URL", "http://thingsboard:9090").strip()
    default_token = os.getenv("TB_DEFAULT_DEVICE_TOKEN", "A1_TEST_TOKEN").strip()

    tb_mqtt_host = os.getenv("TB_MQTT_HOST", "thingsboard").strip()
    tb_mqtt_port = int(os.getenv("TB_MQTT_PORT_INTERNAL", "1883"))
    override_client_id = os.getenv("TB_MQTT_CLIENT_ID", "").strip()
    override_user = os.getenv("TB_MQTT_USERNAME", "").strip()
    override_pass = os.getenv("TB_MQTT_PASSWORD", "")

    sysadmin_user = os.getenv("TB_SYSADMIN_USER", "sysadmin@thingsboard.org").strip()
    sysadmin_pass = os.getenv("TB_SYSADMIN_PASS", "sysadmin")
    sync_interval = int(os.getenv("TB_SYNC_INTERVAL_SEC", "30"))

    sink_pool = MqttSinkPool(tb_mqtt_host, tb_mqtt_port)
    sync_client = ThingsBoardSync(
        tb_http_url=tb_http_url,
        sysadmin_user=sysadmin_user,
        sysadmin_pass=sysadmin_pass,
        cloud_mqtt_host=broker_host,
        cloud_mqtt_port=broker_port,
        sync_interval_sec=sync_interval,
    )
    sync_client.start_background()

    if not broker_host:
        print("[BRIDGE] CLOUD_MQTT_HOST is empty; bridge is idle.", flush=True)
        while True:
            time.sleep(60)

    print(
        f"[BRIDGE] Starting Cloud MQTT -> ThingsBoard bridge\n"
        f"         Cloud Broker : {broker_host}:{broker_port} (TLS={use_tls})\n"
        f"         Subscribe    : {sub_topic}\n"
        f"         ThingsBoard  : {tb_http_url} (auto-sync enabled={bool(sysadmin_user)})",
        flush=True,
    )

    client_id = f"tb-bridge-{os.getpid()}"
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=client_id,
    )

    if broker_user:
        client.username_pw_set(broker_user, broker_pass)

    if use_tls:
        client.tls_set(cert_reqs=ssl.CERT_REQUIRED)

    def on_connect(cli, userdata, flags, reason_code, properties):
        if reason_code == 0:
            print(f"[BRIDGE] Connected to {broker_host}:{broker_port}", flush=True)
            cli.subscribe(sub_topic, qos=1)
            print(f"[BRIDGE] Subscribed to '{sub_topic}'", flush=True)
        else:
            print(f"[BRIDGE] Connect failed: reason_code={reason_code}", flush=True)

    def on_disconnect(cli, userdata, disconnect_flags, reason_code, properties):
        print(f"[BRIDGE] Disconnected (reason_code={reason_code}), reconnecting...", flush=True)

    def on_message(cli, userdata, msg):
        raw_payload = msg.payload.decode("utf-8", errors="replace").strip()
        try:
            json.loads(raw_payload)
        except json.JSONDecodeError as exc:
            print(f"[WARN] Ignored non-JSON message on '{msg.topic}': {exc}", flush=True)
            return

        if override_user:
            try:
                sink_pool.publish(override_client_id or override_user, override_user, override_pass, raw_payload)
                print(f"[OK] {msg.topic} -> ThingsBoard MQTT Basic '{override_user}' ({len(raw_payload)} bytes)", flush=True)
            except Exception as exc:
                print(f"[ERR] Failed to publish to ThingsBoard MQTT Basic: {exc}", flush=True)
            return

        key = extract_device_key(sub_topic, msg.topic, default_token)
        resolved = sync_client.resolve_device(key)

        if resolved and resolved["mode"] == "MQTT_BASIC":
            try:
                sink_pool.publish(
                    resolved["client_id"],
                    resolved["username"],
                    resolved["password"],
                    raw_payload,
                )
                print(
                    f"[OK] {msg.topic} -> ThingsBoard MQTT Basic '{resolved['name']}' ({len(raw_payload)} bytes)",
                    flush=True,
                )
            except Exception as exc:
                print(f"[ERR] Failed MQTT Basic publish for '{resolved['name']}': {exc}", flush=True)
            return

        token = resolved["token"] if resolved else key
        try:
            post_telemetry_http(tb_http_url, token, raw_payload.encode("utf-8"))
            label = resolved["name"] if resolved else token
            print(f"[OK] {msg.topic} -> ThingsBoard device '{label}' ({len(raw_payload)} bytes)", flush=True)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            print(f"[ERR] ThingsBoard HTTP {exc.code} for key '{key}': {body}", flush=True)
        except Exception as exc:
            print(f"[ERR] Failed to forward '{msg.topic}' to ThingsBoard: {exc}", flush=True)

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=2, max_delay=30)

    def handle_signal(signum, frame):
        print("[BRIDGE] Shutting down...", flush=True)
        sync_client.stop()
        client.disconnect()
        sink_pool.stop_all()
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    while True:
        try:
            client.connect(broker_host, broker_port, keepalive=60)
            client.loop_forever()
        except Exception as exc:
            print(f"[ERR] MQTT connection error: {exc}. Retrying in 5s...", flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
