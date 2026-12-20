"""Compatibility mobile ledger: old URLs retained, access now authenticated.

Current student records and receipts are always scoped by school + active
academic session + authenticated admission. No unscoped history is returned.
"""
from datetime import datetime, timezone
import hashlib
import secrets
from flask import Blueprint, request, session, abort, render_template, render_template_string, redirect, url_for
from werkzeug.security import check_password_hash
from bson import ObjectId
from db import school_db as db, get_school
from security_runtime import csrf_token, check_csrf, login_attempt, login_success

studledg_mob_bp = Blueprint("studledg_mob_bp", __name__)

def active_scope(sid):
    if not sid: return None
    rows=list(db.academic_sessions.find({"school_id":sid,"status":"Active"}).limit(2))
    if len(rows)!=1:return None
    row=rows[0];year=row.get("start_year")
    if not isinstance(year,int) or year<2027 or row.get("session_name")!=f"{year}-{year+1}":return None
    return {"school_id":sid,"academic_session":row["session_name"],"status":"Active"}

def revision(s):
    return hashlib.sha256(str(s.get("password_hash","")).encode()).hexdigest()

def parent_student():
    p=session.get("legacy_ledger_parent")
    if not isinstance(p,dict) or not isinstance(p.get("expires"),int) or p["expires"]<int(datetime.now(timezone.utc).timestamp()):
        session.pop("legacy_ledger_parent",None);return None
    key=active_scope(p.get("school_id"))
    if not key or key["academic_session"]!=p.get("academic_session") or not ObjectId.is_valid(p.get("id","")):
        session.pop("legacy_ledger_parent",None);return None
    student=db.student_sessions.find_one({**key,"_id":ObjectId(p["id"]),"adm_code":p.get("adm_code")})
    if not student or not student.get("password_hash") or not secrets.compare_digest(revision(student),str(p.get("revision",""))):
        session.pop("legacy_ledger_parent",None);return None
    return student

def staff_mode():
    return session.get("role") in ("admin","clerk") and bool(session.get("user"))

def staff_student(adm, printing=False):
    from security_admin import require
    from fee_entry import scope
    require("receipt_bp","print") if printing else require("studledg_bp")
    return db.student_sessions.find_one({**scope(),"adm_code":adm})

def owned_student(adm="", printing=False):
    if staff_mode():
        return staff_student(adm,printing)
    if session.get("role") in ("admin","clerk","teacher"):abort(403)
    student=parent_student()
    if student and adm and student["adm_code"]!=adm:abort(403)
    return student

@studledg_mob_bp.after_request
def privacy(response):
    response.headers.update({"Cache-Control":"private, no-store","Pragma":"no-cache","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer"})
    return response

@studledg_mob_bp.route("/studledg_mob",methods=["GET","POST"])
def ledger_home():
    adm=(request.values.get("adm_code") or request.form.get("admission_no") or "").strip().upper()[:128]
    error=""
    if staff_mode():
        from security_admin import require
        require("studledg_bp")
        if not adm:
            return render_template("mobile_ledger_secure.html",staff=True,student=None,adm="",csrf=csrf_token())
        student=staff_student(adm)
        if not student:abort(404)
    else:
        if session.get("role") in ("admin","clerk","teacher"):abort(403)
        if request.method=="POST":
            check_csrf()
            password=request.form.get("password","")
            if not adm or not password or len(password)>512:abort(400)
            attempt=login_attempt(db,"parent-ledger",adm)
            # Admission codes can be reused across historical sessions. Authenticate
            # only a unique current active record with a valid credential.
            candidates=[]
            matches=list(db.student_sessions.find({"adm_code":adm,"status":"Active","password_hash":{"$type":"string"}}).limit(21))
            if len(matches)<=20:
                for item in matches:
                    key=active_scope(item.get("school_id"))
                    if key and key["academic_session"]==item.get("academic_session"):
                        try:
                            if check_password_hash(item["password_hash"],password):candidates.append(item)
                        except (ValueError,TypeError):pass
            if len(candidates)!=1:
                session.pop("legacy_ledger_parent",None)
                error="Invalid admission code or password."
                return render_template("mobile_ledger_secure.html",staff=False,student=None,adm=adm,error=error,csrf=csrf_token()),401
            student=candidates[0];login_success(db,attempt)
            session["legacy_ledger_parent"]={"id":str(student["_id"]),"adm_code":student["adm_code"],"school_id":student["school_id"],"academic_session":student["academic_session"],"revision":revision(student),"expires":int(datetime.now(timezone.utc).timestamp())+1800}
            return redirect(url_for(".ledger_home",adm_code=student["adm_code"]))
        student=owned_student(adm)
        if not student:
            return render_template("mobile_ledger_secure.html",staff=False,student=None,adm=adm,error=error,csrf=csrf_token())
    from fee_entry import ledger
    from security_admin import permitted
    scope={"school_id":student["school_id"],"academic_session":student["academic_session"],"adm_code":student["adm_code"]}
    receipts=sorted(student.get("fee_payments",[]),key=lambda t:str(t.get("date_ist") or t.get("date") or ""),reverse=True)
    try: due=sum(sum(month.values()) for month in ledger(student).values());ledger_error=""
    except (ValueError,KeyError,ArithmeticError,TypeError):due=None;ledger_error="Ledger requires reconciliation. Contact the school."
    # Preserve explicitly scoped legacy receipts, without guessing ownership of
    # historical records which have missing school/session metadata.
    legacy=list(db.transactions.find(scope).sort("date",-1).limit(1000))
    can_print=not staff_mode() or permitted("receipt_bp","print")
    return render_template("mobile_ledger_secure.html",staff=staff_mode(),student=student,adm=student["adm_code"],school=get_school(student["school_id"]),receipts=receipts,legacy=legacy,due=due,ledger_error=ledger_error,can_print=can_print,csrf=csrf_token())

@studledg_mob_bp.post("/studledg_mob/logout")
def ledger_logout():
    check_csrf()
    session.pop("legacy_ledger_parent",None)
    return redirect(url_for(".ledger_home"))

@studledg_mob_bp.get("/studledg_mob/receipt/<receipt_no>")
def current_receipt(receipt_no):
    adm=request.args.get("adm_code","").strip().upper()
    s=owned_student(adm,printing=True)
    if not s:abort(403)
    t=next((x for x in s.get("fee_payments",[]) if x.get("receipt_no")==receipt_no),None)
    if not t:abort(404)
    if t.get("is_cancelled"):abort(410)
    from fee_entry import RECEIPT_TEMPLATE
    from school_wing_print import payment_branding
    return render_template_string(RECEIPT_TEMPLATE,t=t,school=payment_branding(db,s["school_id"],t,get_school(s["school_id"])),year=s["academic_session"])

@studledg_mob_bp.get("/studledg_mob/print/<tran_id>")
def print_transaction(tran_id):
    if not ObjectId.is_valid(tran_id):abort(404)
    adm=request.args.get("adm_code","").strip().upper()
    # Legacy links without an admission code remain usable for an authenticated
    # parent. Staff choose a student first; no record is looked up unscoped.
    if staff_mode() and not adm:
        from security_admin import require
        from fee_entry import scope
        require("receipt_bp","print")
        k=scope()
        row=db.transactions.find_one({"_id":ObjectId(tran_id),"school_id":k["school_id"],"academic_session":k["academic_session"]},{"adm_code":1})
        if not row:abort(404)
        adm=row.get("adm_code","")
    s=owned_student(adm,printing=True)
    if not s:abort(403)
    record=db.transactions.find_one({"_id":ObjectId(tran_id),"school_id":s["school_id"],"academic_session":s["academic_session"],"adm_code":s["adm_code"]})
    if not record:abort(404)
    if record.get("is_cancelled") or str(record.get("status","")).casefold() in ("cancelled","canceled"):abort(410)
    school=get_school(s["school_id"]) or {}
    return render_template("receipt.html",school_name=school.get("school_name",""),school_address=school.get("address",""),school_phone=school.get("phone",""),receipt_no=record.get("receipt_no",""),adm_code=s["adm_code"],student_name=s.get("student_name",""),student_class=s.get("class",""),section=s.get("sec",""),father_name=s.get("father_name",""),date=record.get("date",""),month=record.get("month",""),payment_mode=record.get("payment_mode",record.get("mode","")),remark=record.get("remark",""),paid=record.get("paid",0),balance=record.get("balance",0),**{k:record.get(k,0) for k in ("admission_fee","annual_fee","tuition_fee","transport_fee","devl_fee","eclass","science","computer","kgarten")})
