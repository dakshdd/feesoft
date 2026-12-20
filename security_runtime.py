"""Shared web security helpers. No database or filesystem changes at import."""
import hashlib
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

def session_secret():
    # Honour configured persistent secrets; never fall back to a public default.
    for name in ("FLASK_SECRET_KEY", "SECRET_KEY"):
        value = os.getenv(name, "").strip()
        if value and value not in ("dev_secret", "dev-secret", "default_secret"):
            return value
    # Local installations and unconfigured single-instance deployments keep a
    # private random key outside static/. Multiple workers share the same file.
    path = Path(os.getenv("SGN_SECRET_FILE", str(Path(__file__).resolve().parent / ".sgn_session_key")))
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(secrets.token_hex(32))
            f.flush()
            os.fsync(f.fileno())
    except FileExistsError:
        pass
    for _ in range(50):
        value = path.read_text(encoding="ascii").strip()
        if len(value) >= 64:
            return value
        time.sleep(.02)
    raise RuntimeError("Session key file is incomplete. Set FLASK_SECRET_KEY in environment.")

def configure_session(app):
    app.secret_key = session_secret()
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
    if os.getenv("RENDER", "").lower() == "true" or os.getenv("PASSKEY_ORIGIN", "").startswith("https://"):
        app.config["SESSION_COOKIE_SECURE"] = True

def csrf_token():
    from flask import session
    return session.setdefault("sgn_web_csrf", secrets.token_urlsafe(32))

def check_csrf():
    from flask import request, session, abort
    expected = session.get("sgn_web_csrf", "")
    supplied = request.headers.get("X-SGN-CSRF", "") or request.form.get("csrf", "")
    if not expected or not supplied or not supplied.isascii() or not secrets.compare_digest(expected, supplied):
        abort(403, description="Session expired. Reload the page and try again.")

_ttl_ready = False

def login_attempt(db, channel, identity):
    """Atomic 15-minute account throttle; stores a hash, never a password."""
    from flask import abort
    from pymongo import ReturnDocument
    from pymongo.errors import PyMongoError
    if not isinstance(identity, str) or not identity.strip() or len(identity)>128:
        abort(400, description="Enter a valid username or admission code.")
    now = datetime.now(timezone.utc)
    bucket = int(now.timestamp()) // 900
    key = hashlib.sha256((channel + ":" + identity.strip().casefold()).encode()).hexdigest() + ":" + str(bucket)
    global _ttl_ready
    if not _ttl_ready:
        try:
            db.web_login_attempts.create_index("expires", expireAfterSeconds=0)
            _ttl_ready = True
        except PyMongoError:
            pass  # Login throttling remains active if index creation is restricted.
    try:
        row = db.web_login_attempts.find_one_and_update(
            {"_id": key}, {"$inc": {"count": 1}, "$setOnInsert": {"expires": now + timedelta(hours=1)}},
            upsert=True, return_document=ReturnDocument.AFTER)
    except PyMongoError:
        abort(503, description="Login temporarily unavailable. Try again shortly.")
    if not row or row.get("count", 0) > 12:
        abort(429, description="Too many sign-in attempts. Please wait 15 minutes.")
    return key

def login_success(db, key):
    from pymongo.errors import PyMongoError
    try:
        db.web_login_attempts.delete_one({"_id": key})
    except PyMongoError:
        pass
