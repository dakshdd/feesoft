"""Group-aware TC issuance, without destructive withdrawal or fee changes."""
import hashlib
import json
import re
import secrets
from datetime import datetime, timezone, timedelta, date

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError
from db import master_collection, counters_collection, get_school
from academic_scope import academic_scope
from school_wing_receipts import config, find_group, FIELDS
from school_wing_print import logo_data
from security_admin import super_admin

tc_issue_bp = Blueprint("tc_issue_bp", __name__)
db = master_collection.database
students_col = db.student_sessions
IST = timezone(timedelta(hours=5, minutes=30))
CERT = "issued_transfer_certificate"
STUDENT_FIELDS = ("adm_code", "student_name", "father_name", "mother_name",
                  "dob", "date_of_birth", "doa", "class", "sec")
PROJECTION = {k: 1 for k in (*STUDENT_FIELDS, "school_id", "academic_session",
                              "status", CERT, "fee_version", "updated_at")}

@tc_issue_bp.before_request
def admin_required():
    if not session.get("user") or session.get("role") != "admin":
        abort(403)

def scoped_student(sc, adm):
    return students_col.find_one({**sc, "adm_code": adm.upper().strip(), "status": "Active"}, PROJECTION)

def text(v):
    if v is None: return ""
    if isinstance(v, (datetime,date)): return v.strftime("%Y-%m-%d")
    return str(v)

def identity(student):
    result = {k: text(student.get(k)) for k in STUDENT_FIELDS}
    result["dob"] = result["dob"] or result["date_of_birth"]
    return result

def snapshot(sid, student):
    cfg = config(db, sid)
    group = find_group(cfg, student.get("class"))
    if cfg.get("enabled") is True and not group:
        raise ValueError("This class has no School Group. Assign it in School Group Master before issuing a TC.")
    if group:
        school = {k: text(group.get(k)) for k in FIELDS}
        school["logo_id"] = text(group.get("logo_id"))
        school["group_label"] = text(group.get("label"))
        school["group_prefix"] = text(group.get("prefix"))
    else:
        default = get_school(sid) or {}
        school = {k: text(default.get(k)) for k in FIELDS}
        school["school_name"] = school["school_name"] or text(default.get("name"))
        school["address"] = school["address"] or text(default.get("school_address"))
        school["phone"] = school["phone"] or text(default.get("school_phone"))
        school["logo_id"] = ""
        school["group_label"] = ""
        school["group_prefix"] = ""
    if not school["school_name"] or not school["address"]:
        raise ValueError("School name and address are required. Check School Group Master or School Settings.")
    return school

def display_brand(sid, school):
    return {**school, "logo_data": logo_data(db, sid, school.get("logo_id"))}

def fingerprint(student, school):
    values = {"student_id": str(student["_id"]), "session": student["academic_session"],
              "identity": identity(student), "school": school}
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

def token():
    return session.setdefault("tc_csrf", secrets.token_urlsafe(32))

def legacy_exists(sc, adm):
    # Do not expose unscoped data or auto-migrate historical archives.
    return db.tc.find_one({"adm_code": adm, "$or": [
        {"school_id": sc["school_id"]}, {"school_id": {"$exists": False}}
    ]}, {"_id": 1}) is not None

def tc_number():
    counter = counters_collection.find_one_and_update(
        {"_id": "tc_number"}, {"$inc": {"seq": 1}}, upsert=True,
        return_document=ReturnDocument.AFTER)
    return f"TC-{datetime.now(IST).year}-{counter['seq']:04d}"

@tc_issue_bp.route("/", methods=["GET"])
def tc_home():
    sc = academic_scope()
    q = request.args.get("q", "").strip()[:100]
    tab = request.args.get("tab", "active")
    if tab not in ("active", "issued"): abort(400)
    conditions = {"school_id": sc["school_id"]}
    if tab == "active":
        conditions.update(academic_session=sc["academic_session"], status="Active")
    else:
        conditions[CERT] = {"$exists": True}
    if q:
        regex = {"$regex": re.escape(q), "$options": "i"}
        fields = ["adm_code", "student_name"] if tab == "active" else [
            CERT+".student.adm_code", CERT+".student.student_name", CERT+".tc_number"]
        conditions["$or"] = [{k: regex} for k in fields]
    rows = []
    if q or tab == "issued":
        sort = CERT+".issued_at" if tab == "issued" else "student_name"
        rows = list(students_col.find(conditions, PROJECTION).sort(sort, -1 if tab == "issued" else 1).limit(50))
    return render_template("tc_issue.html", mode="search", students=rows, q=q, tab=tab,
                           academic_session=sc["academic_session"], can_issue=super_admin())

@tc_issue_bp.route("/preview/<adm_code>", methods=["GET"])
def tc_preview(adm_code):
    sc = academic_scope()
    student = scoped_student(sc, adm_code)
    if not student: abort(404)
    if student.get(CERT):
        return redirect(url_for(".reprint_tc", year=sc["academic_session"], adm_code=student["adm_code"]))
    try:
        if legacy_exists(sc, student["adm_code"]):
            raise ValueError("A legacy TC may already exist for this admission number. Ask Super Admin to review it before issuing a new certificate.")
        school = snapshot(sc["school_id"], student)
    except ValueError as exc:
        flash(str(exc), "warning")
        return redirect(url_for(".tc_home"))
    return render_template("tc_issue.html", mode="preview", student=identity(student),
                           school=display_brand(sc["school_id"], school), today=datetime.now(IST).date().isoformat(),
                           csrf=token(), fingerprint=fingerprint(student, school),
                           academic_session=sc["academic_session"], can_issue=super_admin())

@tc_issue_bp.route("/issue/<adm_code>", methods=["POST"])
def issue_tc(adm_code):
    if not super_admin(): abort(403)
    csrf = session.get("tc_csrf")
    received = request.form.get("csrf", "")
    if not csrf or not received.isascii() or not secrets.compare_digest(csrf, received):
        abort(403)
    sc = academic_scope()
    student = scoped_student(sc, adm_code)
    if not student: abort(404)
    if student.get(CERT):
        return redirect(url_for(".reprint_tc", year=sc["academic_session"], adm_code=student["adm_code"]), code=303)
    try:
        if legacy_exists(sc, student["adm_code"]):
            raise ValueError("Review the legacy TC for this admission before issuing a new one.")
        school = snapshot(sc["school_id"], student)
        preview = request.form.get("fingerprint", "")
        if not secrets.compare_digest(preview, fingerprint(student, school)):
            raise ValueError("Student or school details changed. Review the new preview.")
        issue_date = date.fromisoformat(request.form.get("issue_date", ""))
        leaving_date = date.fromisoformat(request.form.get("leaving_date", ""))
        if issue_date > datetime.now(IST).date():
            raise ValueError("TC issue date cannot be in the future.")
        reason = request.form.get("reason", "").strip()
        values = {"reason":reason}
        for k in ("conduct","result","remarks"):
            values[k] = request.form.get(k, "").strip()
        if not reason or any(len(v)>1000 for v in values.values()):
            raise ValueError("Enter a reason; each text field must be 1,000 characters or less.")
        if request.form.get("confirm") != "yes":
            raise ValueError("Confirm this certificate does not withdraw the student or close the fee account.")
        now = datetime.now(IST)
        cert = {"tc_number": tc_number(), "student": identity(student), "school": school,
                "academic_session": sc["academic_session"], "issue_date": issue_date.isoformat(),
                "leaving_date": leaving_date.isoformat(), **values, "issued_at": now.astimezone(timezone.utc),
                "issued_at_ist": now.isoformat(timespec="seconds"), "issued_by": session["user"]}
        # Store one immutable certificate in the original scoped session document.
        # No delete, status change, ledger mutation, or second archive write.
        selector = {**sc, "_id": student["_id"], "status":"Active", CERT:{"$exists":False}}
        for k in (*STUDENT_FIELDS, "fee_version", "updated_at"):
            selector[k] = student[k] if k in student else {"$exists":False}
        result = students_col.update_one(selector, {"$set": {CERT: cert}})
        if not result.modified_count:
            fresh = students_col.find_one({**sc, "_id":student["_id"]}, {CERT:1})
            if not fresh or not fresh.get(CERT):
                raise ValueError("Student record changed. Review the preview and retry.")
        return redirect(url_for(".reprint_tc", year=sc["academic_session"], adm_code=student["adm_code"]), code=303)
    except (ValueError, TypeError) as exc:
        flash(str(exc), "warning")
    except PyMongoError:
        flash("TC save could not be confirmed. Check Issued TC before retrying.", "warning")
    return redirect(url_for(".tc_preview", adm_code=student["adm_code"]), code=303)

@tc_issue_bp.route("/issued/<year>/<adm_code>", methods=["GET"])
def reprint_tc(year, adm_code):
    # Old session print remains available without reading another school's data.
    if not re.fullmatch(r"\d{4}-\d{4}", year): abort(404)
    sid = session.get("school_id") or "SCHOOL001"
    doc = students_col.find_one({"school_id":sid,"academic_session":year,
                                  "adm_code":adm_code.upper().strip(),CERT:{"$exists":True}}, {CERT:1})
    if not doc or not doc.get(CERT): abort(404)
    cert = doc[CERT]
    return render_template("tc_issue.html", mode="issued", cert=cert,
                           student=cert["student"], school=display_brand(sid,cert["school"]))
