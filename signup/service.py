"""Single-worker signup service. ThingsBoard owns all active accounts and passwords."""
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import uuid
from contextlib import closing
from http import HTTPStatus
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

TB = os.environ["TB_URL"].rstrip("/")
ADMIN = {"username": os.environ["SIGNUP_TENANT_EMAIL"], "password": os.environ["SIGNUP_TENANT_PASSWORD"]}
STATE = os.environ.get("SIGNUP_STATE", "/state/pending.db")
EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
LOG = logging.getLogger("gunicorn.error")


class Failure(Exception):
    def __init__(self, status):
        self.status = status


def api(path, token=None, body=None, method=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Authorization"] = "Bearer " + token
    req = Request(TB + path, headers=headers, method=method,
                  data=json.dumps(body).encode() if body is not None else None)
    with urlopen(req, timeout=8) as response:
        data = response.read()
        if not data:
            return None
        if response.headers.get_content_type() == "text/plain":
            return data.decode()
        return json.loads(data)


def find_user(token, email):
    page = 0
    while True:
        query = urlencode(dict(textSearch=email, page=page, pageSize=100))
        result = api("/api/users?" + query, token)
        for user in result["data"]:
            if user["email"].casefold() == email.casefold():
                return user
        if not result["hasNext"]:
            return None
        page += 1


def pending(db, email, password, existing):
    row = db.execute("SELECT tag, proof, activation FROM pending WHERE email=?", (email,)).fetchone()
    if not row and existing:
        raise Failure(409)
    tag = row[0] if row else uuid.uuid4().hex
    proof = hashlib.scrypt(password.encode(), salt=bytes.fromhex(tag), n=2**14, r=8, p=1)
    if row:
        if not hmac.compare_digest(row[1], proof):
            raise Failure(409)
        return tag, row[2]
    db.execute("INSERT INTO pending(email,tag,proof) VALUES(?,?,?)", (email, tag, proof))
    return tag, None


def private_customer(token, tag):
    title = "Agri-" + tag
    try:
        customer = api("/api/tenant/customers?" + urlencode({"customerTitle": title}), token)
    except HTTPError as exc:
        if exc.code != 404:
            raise
        customer = None
    if not customer:
        customer = api("/api/customer", token, {"title": title, "additionalInfo": {"signupId": tag}})
    if (customer.get("additionalInfo") or {}).get("signupId") != tag:
        raise Failure(503)
    return customer["id"]


def forget(db, email):
    db.execute("DELETE FROM pending WHERE email=?", (email,))


def signup(db, email, password):
    token = api("/api/auth/login", body=ADMIN)["token"]
    if api("/api/auth/user", token)["authority"] != "TENANT_ADMIN":
        raise Failure(503)
    existing = find_user(token, email)
    tag, activation = pending(db, email, password, existing)
    customer = private_customer(token, tag)
    if existing:
        if (existing.get("customerId") != customer or existing.get("authority") != "CUSTOMER_USER"
                or (existing.get("additionalInfo") or {}).get("signupId") != tag):
            raise Failure(409)
        user = existing
    else:
        try:
            user = api("/api/user?sendActivationMail=false", token, {
                "email": email, "authority": "CUSTOMER_USER", "customerId": customer,
                "additionalInfo": {"signupId": tag}})
        except HTTPError as exc:
            if exc.code != 400:
                raise
            # A duplicate in another tenant is invisible to our tenant search.
            # Clean up only our empty, uniquely marked customer.
            cid = str(uuid.UUID(customer["id"]))
            for resource in ("users", "devices"):
                if api(f"/api/customer/{cid}/{resource}?page=0&pageSize=1", token)["data"]:
                    raise Failure(409)
            error = str(json.loads(exc.read()).get("message", "")).lower()
            api("/api/customer/" + cid, token, method="DELETE")
            forget(db, email)
            raise Failure(409 if "already" in error else 400) from None

    uid = str(uuid.UUID(user["id"]["id"]))
    if not activation:
        link = api(f"/api/user/{uid}/activationLink", token)
        activation = parse_qs(urlsplit(link).query)["activateToken"][0]
        # Save the original one-use token before attempting activation. A retry
        # after a lost response must never generate a fresh activation link.
        db.execute("UPDATE pending SET activation=? WHERE email=?", (activation, email))
    try:
        api("/api/noauth/activate?sendActivationMail=false",
            body={"activateToken": activation, "password": password})
    except HTTPError as exc:
        if exc.code not in (400, 401, 404):
            raise
        # The original activation might already have committed before a timeout.
        try:
            jwt = api("/api/auth/login", body={"username": email, "password": password})["token"]
        except HTTPError as login_error:
            if login_error.code not in (400, 401):
                raise
            raise Failure(400) from None
        if api("/api/auth/user", jwt)["id"]["id"] != uid:
            raise Failure(409)
    forget(db, email)


def handle(env):
    if env.get("PATH_INFO") != "/agri/accounts/register":
        raise Failure(404)
    if env.get("REQUEST_METHOD") != "POST":
        raise Failure(405)
    if env.get("CONTENT_TYPE", "").split(";")[0].strip().lower() != "application/json":
        raise Failure(415)
    try:
        size = int(env.get("CONTENT_LENGTH") or 0)
        if not 0 < size <= 4096:
            raise Failure(413)
        body = json.loads(env["wsgi.input"].read(size))
        if not isinstance(body, dict) or set(body) != {"email", "password"}:
            raise Failure(400)
        email = body["email"].strip().lower()
        password = body["password"]
        if (len(email) > 254 or not EMAIL.fullmatch(email) or not isinstance(password, str)
                or len(password) < 10 or len(password.encode()) > 72 or "\x00" in password):
            raise Failure(400)
    except (AttributeError, ValueError, UnicodeError):
        raise Failure(400) from None
    with closing(sqlite3.connect(STATE, isolation_level=None)) as db:
        db.execute("PRAGMA secure_delete = ON")
        db.execute("CREATE TABLE IF NOT EXISTS pending (email TEXT PRIMARY KEY, tag TEXT, proof BLOB, activation TEXT)")
        signup(db, email, password)
    return 201


def application(env, start_response):
    try:
        status = handle(env)
    except Failure as exc:
        status = exc.status
    except Exception as exc:
        # Upstream URLs, activation links, request bodies and credentials are sensitive.
        LOG.warning("Signup unavailable (%s, upstream status %s)", type(exc).__name__, getattr(exc, "code", "-"))
        status = 503
    payload = json.dumps({"status": status}).encode()
    start_response(f"{status} {HTTPStatus(status).phrase}", [
        ("Content-Type", "application/json"), ("Content-Length", str(len(payload))), ("Cache-Control", "no-store")])
    return [payload]
