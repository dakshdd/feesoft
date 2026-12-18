"""Optional, owner-only WebAuthn login for the 16-Dec SGN security model."""
import os
import secrets
import json
import hashlib
import base64
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit

from flask import (Blueprint, current_app, request, session, render_template,
                   jsonify, redirect, url_for, abort)
from werkzeug.security import check_password_hash
from pymongo import ReturnDocument
from db import school_db, users_collection
from security_admin import (super_identity, super_admin, account_active,
                            account_version, record_login)

bp = Blueprint("super_passkey", __name__, url_prefix="/super-passkey")
IST = timezone(timedelta(hours=5, minutes=30))


def _encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode(data):
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def configuration():
    origin = os.getenv("PASSKEY_ORIGIN", "").rstrip("/")
    parsed = urlsplit(origin)
    secret = current_app.secret_key or ""
    if (not origin or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment
            or not (parsed.scheme == "https" or
                    (parsed.scheme == "http" and parsed.hostname == "localhost"))
            or len(secret) < 32 or secret == "dev_secret"):
        return None
    try:
        import webauthn
        from webauthn.helpers import structs
    except ImportError:
        return None
    return origin, parsed.hostname, webauthn, structs


def owner():
    uid = super_identity()
    user = users_collection.find_one({"_id": uid, "role": "admin"}) if uid else None
    return user if account_active(user) else None


def matching_owner(user):
    return {"_id": user["_id"], "role": "admin",
            "username": user["username"], "password_hash": user["password_hash"],
            "auth_revision": user.get("auth_revision"), "active": {"$ne": False},
            "status": {"$nin": ["inactive", "disabled"]}}


def credential(user):
    item = (user or {}).get("super_passkey")
    if not isinstance(item, dict) or item.get("version") != account_version(user):
        return None
    return item


def fail(message, status=400):
    return jsonify(ok=False, message=message), status


def audit(user, action, status):
    if not user:
        return
    try:
        school_db.audit_events.insert_one({
            "school_id": user.get("school_id") or "SCHOOL001",
            "username": user["username"], "role": "admin",
            "endpoint": "super_passkey." + action, "method": "POST",
            "status": status, "time_ist": datetime.now(IST).isoformat(timespec="seconds")})
    except Exception:
        current_app.logger.exception("Passkey audit write failed")


@bp.after_request
def no_cache(response):
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    return response


@bp.route("/login")
def login_page():
    if session.get("user"):
        return redirect(url_for("dashboard"))
    return render_template("super_passkey.html", settings=False, enabled=bool(configuration()),
                           csrf=session.setdefault("passkey_csrf", secrets.token_urlsafe(32)))


@bp.route("/settings")
def settings_page():
    if not super_admin():
        abort(403)
    return render_template("super_passkey.html", settings=True, enabled=bool(configuration()),
                           registered=bool(credential(owner())),
                           csrf=session.setdefault("passkey_csrf", secrets.token_urlsafe(32)))


def post_check(settings=False):
    cfg = configuration()
    if not cfg:
        return None, fail("Passkey login is not configured. Use password login.", 503)
    if request.headers.get("Origin") != cfg[0] or not request.is_json:
        return None, fail("Invalid request origin.", 403)
    if not request.content_length or request.content_length > 65536:
        return None, fail("Invalid request size.", 400)
    token = request.headers.get("X-Passkey-CSRF", "")
    expected = session.get("passkey_csrf", "")
    if not expected or not token.isascii() or not secrets.compare_digest(token, expected):
        return None, fail("Session expired. Reload the page.", 403)
    if settings and not super_admin():
        return None, fail("Super Admin sign-in required.", 403)
    if not settings and session.get("user"):
        return None, fail("Log out before signing in.", 403)
    return cfg, None


def password_check(user, password):
    if not isinstance(password, str) or not 0 < len(password) <= 512:
        return False
    # Authenticated owner-only endpoint; throttle repeated password confirmations.
    now = datetime.now(timezone.utc)
    query = matching_owner(user)
    query["$or"] = [{"passkey_password_attempt": {"$exists": False}},
                    {"passkey_password_attempt": {"$lte": now - timedelta(seconds=3)}}]
    claimed = users_collection.update_one(query, {"$set": {"passkey_password_attempt": now}})
    if not claimed.matched_count:
        return False
    try:
        return check_password_hash(user["password_hash"], password)
    except (TypeError, ValueError):
        return False


def challenge_collection():
    col = school_db.super_passkey_challenges
    col.create_index("expires_at", expireAfterSeconds=0)
    return col


def issue(flow, user, options, webauthn):
    col = challenge_collection()
    old = session.pop("passkey_" + flow, None)
    if old:
        col.delete_one({"_id": old})
    key = secrets.token_urlsafe(32)
    col.insert_one({"_id": key, "flow": flow, "uid": user["_id"],
                    "version": account_version(user), "challenge": options.challenge,
                    "csrf": session["passkey_csrf"],
                    "expires_at": datetime.now(timezone.utc) + timedelta(minutes=3)})
    session["passkey_" + flow] = key
    return jsonify(ok=True, options=json.loads(webauthn.options_to_json(options)))


def consume(flow, user):
    key = session.pop("passkey_" + flow, None)
    if not key or not user:
        return None
    return school_db.super_passkey_challenges.find_one_and_delete({
        "_id": key, "flow": flow, "uid": user["_id"],
        "version": account_version(user), "csrf": session.get("passkey_csrf"),
        "expires_at": {"$gt": datetime.now(timezone.utc)}})


def handle_id(user):
    return hashlib.sha256(("daksh-super-admin:" + str(user["_id"])).encode()).digest()


@bp.post("/register/start")
def register_start():
    cfg, err = post_check(True)
    if err: return err
    origin, rp_id, wa, s = cfg
    user = owner()
    if not user or credential(user):
        return fail("Remove the existing passkey before registering another.")
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not password_check(user, data.get("password")):
        audit(user, "register_password", 403)
        return fail("Password incorrect or too many attempts. Wait a few seconds.", 403)
    options = wa.generate_registration_options(
        rp_id=rp_id, rp_name="Daksh D School ERP", user_id=handle_id(user),
        user_name=user["username"], user_display_name="Super Admin",
        timeout=120000, authenticator_selection=s.AuthenticatorSelectionCriteria(
            authenticator_attachment=s.AuthenticatorAttachment.PLATFORM,
            resident_key=s.ResidentKeyRequirement.REQUIRED,
            user_verification=s.UserVerificationRequirement.REQUIRED))
    return issue("register", user, options, wa)


@bp.post("/register/finish")
def register_finish():
    cfg, err = post_check(True)
    if err: return err
    origin, rp_id, wa, _ = cfg
    user = owner()
    ch = consume("register", user)
    if not ch or credential(user):
        return fail("Registration expired. Start again.")
    try:
        result = wa.verify_registration_response(
            credential=request.get_json(), expected_challenge=bytes(ch["challenge"]),
            expected_rp_id=rp_id, expected_origin=origin, require_user_verification=True)
    except Exception:
        audit(user, "registration", 403)
        return fail("Passkey verification failed. Please retry.", 403)
    item = {"id": _encode(result.credential_id),
            "key": _encode(result.credential_public_key),
            "counter": result.sign_count, "version": account_version(user),
            "created_at": datetime.now(timezone.utc)}
    q = matching_owner(user)
    q["super_passkey.version"] = {"$ne": account_version(user)}
    if not users_collection.update_one(q, {"$set": {"super_passkey": item}}).matched_count:
        return fail("Account changed. Sign in and retry.", 409)
    audit(user, "registration", 200)
    return jsonify(ok=True)


@bp.post("/login/start")
def login_start():
    cfg, err = post_check()
    if err: return err
    _, rp_id, wa, s = cfg
    user = owner()
    item = credential(user)
    if not item:
        return fail("No active Super Admin passkey. Use password login.", 403)
    options = wa.generate_authentication_options(
        rp_id=rp_id, timeout=120000,
        allow_credentials=[s.PublicKeyCredentialDescriptor(id=_decode(item["id"]))],
        user_verification=s.UserVerificationRequirement.REQUIRED)
    return issue("login", user, options, wa)


@bp.post("/login/finish")
def login_finish():
    cfg, err = post_check()
    if err: return err
    origin, rp_id, wa, _ = cfg
    user = owner()
    ch = consume("login", user)
    item = credential(user)
    if not ch or not item:
        return fail("Login expired. Start again.", 403)
    try:
        payload = request.get_json()
        if not isinstance(payload, dict) or payload.get("id") != item["id"]:
            raise ValueError("Wrong credential")
        supplied_handle = payload.get("response", {}).get("userHandle")
        if supplied_handle and _decode(supplied_handle) != handle_id(user):
            raise ValueError("Wrong user")
        result = wa.verify_authentication_response(
            credential=payload, expected_challenge=bytes(ch["challenge"]),
            expected_rp_id=rp_id, expected_origin=origin,
            credential_public_key=_decode(item["key"]),
            credential_current_sign_count=item["counter"], require_user_verification=True)
    except Exception:
        audit(user, "login_failed", 403)
        return fail("Passkey verification failed. Use password login or retry.", 403)
    q = matching_owner(user)
    q.update({"super_passkey.id": item["id"], "super_passkey.version": item["version"],
              "super_passkey.counter": item["counter"]})
    updated = users_collection.find_one_and_update(
        q, {"$set": {"super_passkey.counter": result.new_sign_count}},
        return_document=ReturnDocument.AFTER)
    if not account_active(updated) or not credential(updated):
        return fail("Account or passkey changed. Sign in again.", 403)
    session.clear()
    session.permanent = True
    session.update(user=updated["username"], role="admin", account_id=str(updated["_id"]),
                   account_version=account_version(updated),
                   school_id=updated.get("school_id") or "SCHOOL001")
    record_login(updated)
    audit(updated, "login_success", 200)
    return jsonify(ok=True, redirect=url_for("dashboard"))


@bp.post("/revoke")
def revoke():
    cfg, err = post_check(True)
    if err: return err
    user = owner()
    data = request.get_json(silent=True)
    if not user or not isinstance(data, dict) or not password_check(user, data.get("password")):
        audit(user, "revoke_password", 403)
        return fail("Password incorrect or too many attempts. Wait a few seconds.", 403)
    updated = users_collection.find_one_and_update(
        matching_owner(user), {"$unset": {"super_passkey": ""},
                               "$set": {"auth_revision": secrets.token_urlsafe(32)}},
        return_document=ReturnDocument.AFTER)
    if not updated:
        return fail("Account changed. Sign in again.", 409)
    audit(updated, "revoked", 200)
    session.clear()
    return jsonify(ok=True, redirect=url_for("login"))
