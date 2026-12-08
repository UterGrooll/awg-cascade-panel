import base64
import hmac
from io import BytesIO
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import string
import threading
import time
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Flask, abort, redirect, render_template, request, send_file, session, url_for


CONF = Path(os.environ.get("VPN_PANEL_CONFIG", "/etc/awg-panel"))
CONFIG = json.loads((CONF / "settings.json").read_text())
DATABASE = Path(CONFIG.get("database", "/var/lib/awg-panel/labels.sqlite3"))
VPN_ADDRESS = CONFIG.get("vpn_address")
VPN_ADMIN = CONFIG.get("vpn_admin")
ALLOWED_HOSTS = {"localhost", "127.0.0.1"}
if VPN_ADDRESS:
    ALLOWED_HOSTS.add(VPN_ADDRESS)
FAMILY = re.compile(r"family_[0-9a-zA-Z]{8}")

LOCAL_ZONE = ZoneInfo("Europe/Moscow")
app = Flask(__name__)
app.config.update(
    SECRET_KEY=CONFIG["secret_key"], SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
    SESSION_COOKIE_NAME="__Host-vpn-panel", PERMANENT_SESSION_LIFETIME=28800,
    MAX_CONTENT_LENGTH=4096, TRUSTED_HOSTS=sorted(ALLOWED_HOSTS),
)

state = {"updated": 0, "data": None, "data_at": 0, "connected": False}
state_lock = threading.Lock()
remote_lock = threading.Lock()
refresh_signal = threading.Event()
login_lock = threading.Lock()
login_attempts = {}


class RemoteError(Exception):
    pass


def backend(action, profile=None):
    payload = {"action": action}
    if profile is not None:
        payload["id"] = profile
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(48)
            client.connect("/run/awg-panel-helper.sock")
            client.sendall((json.dumps(payload) + "\n").encode())
            client.shutdown(socket.SHUT_WR)
            with client.makefile("rb") as stream:
                reply = json.loads(stream.readline(262144))
    except (OSError, ValueError) as error:
        raise RemoteError("Локальный помощник не ответил. Обновите список перед повтором.") from error
    if "error" in reply:
        raise RemoteError(reply["error"])
    return reply


def poll():
    while True:
        refresh_signal.clear()
        with remote_lock:
            try:
                data = backend("status")
            except RemoteError:
                data = None
            now = int(time.time())
            with state_lock:
                state.update(updated=now, connected=data is not None)
                if data is not None:
                    state.update(data=data, data_at=now)
        refresh_signal.wait(45)


def db():
    connection = sqlite3.connect(DATABASE)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS labels (id TEXT PRIMARY KEY, label TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS operations (at INTEGER NOT NULL, "
        "action TEXT NOT NULL, id TEXT NOT NULL)"
    )
    return connection


def saved_labels():
    with closing(db()) as connection:
        return dict(connection.execute("SELECT id, label FROM labels"))


def remember(profile, label):
    with closing(db()) as connection, connection:
        connection.execute("INSERT OR IGNORE INTO labels VALUES (?, ?)", (profile, label))
        return connection.execute("SELECT label FROM labels WHERE id=?", (profile,)).fetchone()[0]


@app.before_request
def require_admin_source():
    try:
        source = ipaddress.ip_address(request.remote_addr)
    except (TypeError, ValueError):
        abort(403)
    host = request.host.partition(":")[0]
    if host not in ALLOWED_HOSTS:
        abort(403)
    if not source.is_loopback and (str(source) != VPN_ADMIN or host != VPN_ADDRESS):
        abort(403)
    if request.method == "POST":
        token = request.form.get("csrf", "")
        expected = session.get("csrf")
        if not expected or not hmac.compare_digest(token.encode(), expected.encode()):
            abort(403)


@app.after_request
def safe_headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'self'; img-src 'self' data:; "
        "script-src 'self'; connect-src 'self'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"
    )
    return response


def timestamp(value):
    if not value:
        return "—"
    return datetime.fromtimestamp(value, LOCAL_ZONE).strftime("%d.%m %H:%M:%S")


def traffic_bytes(value):
    if value is None:
        return "—"
    for unit in ("Б", "КиБ", "МиБ", "ГиБ"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "Б" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} ТиБ"


app.jinja_env.filters["traffic"] = traffic_bytes
app.jinja_env.filters["stamp"] = timestamp


@app.route("/login", methods=("GET", "POST"))
def login():
    if request.method == "GET":
        session.setdefault("csrf", secrets.token_urlsafe(24))
        return render_template("login.html")
    now = time.monotonic()
    ip = request.remote_addr
    with login_lock:
        recent = [item for item in login_attempts.get(ip, []) if now - item < 120]
        if len(recent) >= 8:
            return render_template("login.html", error="Повторите вход через две минуты."), 429
        login_attempts[ip] = recent + [now]
    supplied = request.form.get("password", "").encode()
    expected = CONFIG["password_sha256"]
    if hmac.compare_digest(hmac.digest(b"vpn-panel-login", supplied, "sha256").hex(), expected):
        with login_lock:
            login_attempts.pop(ip, None)
        session.clear()
        session.update(owner=True, csrf=secrets.token_urlsafe(24))
        session.permanent = True
        return redirect(url_for("dashboard"), code=303)
    return render_template("login.html", error="Пароль не подошёл."), 401


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"), code=303)


def health_view(snapshot):
    data = snapshot["data"] or {}
    fresh = snapshot["updated"] and time.time() - snapshot["updated"] < 100
    active = fresh and snapshot["connected"]
    entry = data.get("entry") if active else None
    probe = data.get("exit_probe") if active else None
    exit_ok = bool(probe and probe["ip"] == CONFIG["eu"])
    return {
        "entry": entry, "data_live": active, "probe": probe,
        "link": data.get("link") if active else None,
        "ru_state": ("ok" if entry else "warn") if active else "idle",
        "link_state": ("ok" if exit_ok else "warn") if active else "idle",
        "eu_state": ("ok" if exit_ok else "warn") if active else "idle",
    }


@app.get("/")
def dashboard():
    if not session.get("owner"):
        return redirect(url_for("login"))
    with state_lock:
        snapshot = state.copy()
    labels = saved_labels()
    clients = (snapshot["data"] or {}).get("clients", [])
    return render_template(
        "dashboard.html", config=CONFIG, state=snapshot, health=health_view(snapshot),
        clients=clients, labels=labels,
        new_profile="family_" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(8)),
        notice=session.pop("notice", None),
    )


@app.post("/refresh")
def refresh():
    if not session.get("owner"):
        abort(403)
    refresh_signal.set()
    session["notice"] = "Проверка запрошена. Результат обновится на этой странице."
    return redirect(url_for("dashboard"), code=303)


@app.post("/clients")
def add():
    if not session.get("owner"):
        abort(403)
    profile = request.form.get("id", "")
    label = request.form.get("label", "").strip()
    if not FAMILY.fullmatch(profile) or not 1 <= len(label) <= 64:
        abort(400)
    label = remember(profile, label)
    return operation("add", profile, label)


@app.get("/clients/<profile>/revoke")
def revoke(profile):
    if not session.get("owner") or not FAMILY.fullmatch(profile):
        abort(403)
    label = saved_labels().get(profile, profile)
    return render_template("revoke.html", profile=profile, label=label)


@app.post("/clients/<profile>/<action>")
def change(profile, action):
    if not session.get("owner") or not FAMILY.fullmatch(profile) or action not in ("qr", "remove", "download"):
        abort(403)
    return operation(action, profile, saved_labels().get(profile, profile))


def operation(action, profile, label):
    try:
        with remote_lock:
            reply = backend(action, profile)
            if action == "remove":
                with state_lock:
                    data = state["data"]
                    if data is not None:
                        state["data"] = {
                            **data, "clients": [peer for peer in data["clients"] if peer["id"] != profile],
                        }
    except RemoteError as error:
        return render_template("result.html", label=label, error=str(error), profile=profile, action=action), 502
    finally:
        if action != "download":
            refresh_signal.set()
    with closing(db()) as connection, connection:
        connection.execute("INSERT INTO operations VALUES (?, ?, ?)", (int(time.time()), action, profile))
    if action == "remove":
        session["notice"] = "Доступ отозван."
        return redirect(url_for("dashboard"), code=303)
    if action == "download":
        return send_file(
            BytesIO(base64.b64decode(reply["config"], validate=True)),
            mimetype="application/octet-stream", as_attachment=True,
            download_name=f"{profile}.conf", conditional=False,
        )
    return render_template("result.html", label=label, profile=profile, qr=reply.get("qr"))


if not os.environ.get("VPN_PANEL_NO_POLLER"):
    threading.Thread(target=poll, name="vpn-status", daemon=True).start()
