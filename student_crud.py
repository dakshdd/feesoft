import secrets
import re
from datetime import datetime, timezone, timedelta
from flask import Blueprint, request, session, abort, redirect, url_for, render_template, jsonify, send_file
from io import BytesIO
from werkzeug.security import generate_password_hash
from pymongo.errors import PyMongoError
from db import master_collection, get_school
from academic_sessions import ensure_active_session
from app import planned_config, parent_print
from admission_policy import ADMISSION_CATEGORIES, is_ews, category_amount, bus_master_list, validate_bus
from fee_entry import cents, gross_rows, ledger
from dynamic_structure import money, annual
from admission_details import (profile_values,state_values,concession_values,transport_profile,transport_percent,document_state,template_context,EDITABLE_STATES,DOCUMENT_TYPES)
from student_photo_store import save_photo, scoped_photo_response, scoped_photo_available
# DAKSH GROUP PRINT BRANDING
from school_wing_print import print_branding

student_crud_bp = Blueprint('student_crud_bp', __name__)

def context():
    role=session.get('role')
    if not session.get('user') or role not in ('admin','clerk'): abort(403)
    if role=='clerk':
        from security_admin import require_clerk_student_route
        require_clerk_student_route((request.endpoint or '').rsplit('.',1)[-1], request.method)
    db=master_collection.database
    sid=session.get('school_id') or 'SCHOOL001'
    active=ensure_active_session(db,sid)
    if not active or active.get('start_year', 0) < 2027: abort(409)
    return db, {'school_id':sid,'academic_session':active['session_name']}

def find_student(adm_code):
    db,sc=context()
    return db.student_sessions.find_one({**sc,'status':{'$in':list(EDITABLE_STATES)},'adm_code':adm_code.strip().upper()})

def show(adm='', error='', printing=False):
    db,sc=context()
    s=find_student(adm) if adm else None
    heads,structures,transport,routes=planned_config(db,sc)
    applications=list(db.student_sessions.find({**sc,"status":{"$in":["Pending","Rejected"]}},
        {"adm_code":1,"student_name":1,"class":1,"sec":1,"status":1}).sort("created_at",-1).limit(100)) if not adm else []
    return render_template("admission_modify.html",s=s,adm=adm,error=error or ("Student not found" if adm and not s else ""),
        year=sc["academic_session"],buses=bus_master_list(db,sc["school_id"]),stands=routes,applications=applications,
        classes=sorted(set(structures)|({s["class"]} if s else set())),csrf=session.setdefault("modify_csrf",secrets.token_urlsafe(32)),
        printing=printing,school=print_branding(db,s,get_school(sc["school_id"]) or {}),updated=request.args.get("updated")=="1",actor=session["user"],role=session.get("role"),**template_context())

@student_crud_bp.get('/search')
def search_students():
    db,sc=context()
    q=request.args.get('q','').strip()[:100]
    if not q: return jsonify([])
    query={**sc,'status':{'$in':list(EDITABLE_STATES)},'$or':[{k:{'$regex':re.escape(q),'$options':'i'}} for k in ('adm_code','student_name')]}
    return jsonify([{k:str(x.get(k) or '') for k in ('adm_code','student_name','class','sec','status')} for x in db.student_sessions.find(query,{'adm_code':1,'student_name':1,'class':1,'sec':1,'status':1}).limit(50)])

@student_crud_bp.route('/mastmodi/')
@student_crud_bp.route('/modify')
def modify_admission():
    return show(request.args.get('adm_code','').strip().upper())

@student_crud_bp.route('/update',methods=['POST'])
@student_crud_bp.route('/modify/update',methods=['POST'])
def update_admission():
    if request.content_length and request.content_length>20*1024*1024: abort(413)
    db,sc=context()
    if not secrets.compare_digest(session.get('modify_csrf','!'),request.form.get('csrf','')): abort(403)
    adm=request.form.get('adm_code','').strip().upper()
    old=find_student(adm)
    if not old: abort(404)
    try:
        if request.form.get("academic_session")!=sc["academic_session"]: raise ValueError("Session changed. Reload the form.")
        if request.form.get("record_version")!=str(old.get("fee_version",0)): raise ValueError("Record changed. Reload and retry.")
        update=profile_values(request.form,old)
        category=update["catg"]
        office=state_values(request.form,session.get("role"),session["user"],old)
        update.update(office)
        cls=request.form.get("class","");sec=request.form.get("sec","")
        if sec not in ("A","B","C","D","E"): raise ValueError("Invalid section.")
        update.update({"class":cls,"sec":sec})
        old_stand=old.get("transport_stand") or "NIL"
        stand=request.form.get("transport_stand",old_stand) or "NIL"
        if request.form.get("transport_required")=="No": stand="NIL"
        if request.form.get("transport_required")=="Yes" and stand=="NIL": raise ValueError("Select a transport stand.")
        bus=validate_bus(db,sc["school_id"],request.form.get("bus_number",old.get("bus_number","")),old.get("bus_number",""))
        if stand=="NIL" and old_stand!="NIL": bus=""
        transport_info=transport_profile(request.form,stand,old)
        update.update(transport_info,bus_number=bus)
        changed_transport=(stand!=old_stand or transport_info["transport_start_month"]!=(old.get("transport_start_month") or "April"))
        exemption_changed=is_ews(category)!=is_ews(old.get("catg"))
        discount=0 if is_ews(category) else cents(request.form.get("discount",old.get("discount",0)))/100
        confirming=old["status"]!="Active" and office["status"]=="Active"
        recalc=cls!=old["class"] or exemption_changed or discount!=old.get("discount",0) or changed_transport or confirming
        if recalc:
            if old.get("fee_payments") or old.get("transport_monthly_due") is not None:
                raise ValueError("Fee/class/transport changes are locked after payment history or scheduled transport changes. Profile edits remain available.")
            candidate=dict(old)
            if cls!=old["class"] or exemption_changed or changed_transport or confirming:
                heads,structures,transport,routes=planned_config(db,sc)
                if cls not in structures: raise ValueError("Configure class fee structure first.")
                rate=old.get("transport_charges",0)
                if changed_transport or confirming:
                    rate=0
                    if stand!="NIL":
                        route=next((r for r in routes if r["stand"]==stand),None)
                        if not route: raise ValueError("Select an active transport stand.")
                        rate=money(route["charges"])
                fees={}
                for h in heads:
                    k=h["code"]
                    if k=="transport_fee" and not (changed_transport or confirming) and k in old.get("fee_heads",{}):
                        fees[k]=dict(old["fee_heads"][k])
                        continue
                    amount=category_amount(category,k,money(rate if k=="transport_fee" else structures[cls][k]))
                    percent=transport_percent(h["month_percent"],transport_info["transport_start_month"]) if k=="transport_fee" else h["month_percent"]
                    fees[k]={"name":h["name"],"amount":amount,"month_percent":percent}
                if not (changed_transport or confirming) and "transport_fee" in old.get("fee_heads",{}) and "transport_fee" not in fees:
                    fees["transport_fee"]=dict(old["fee_heads"]["transport_fee"])
                candidate["fee_heads"]=fees
                update.update(transport_stand=stand,transport_charges=rate)
            rows=gross_rows(candidate)
            fees={k:{**h,"annual":sum(r[k] for r in rows.values())/100} for k,h in candidate["fee_heads"].items()}
            gross=sum(sum(r.values()) for r in rows.values())/100
            if discount>gross: raise ValueError("Discount exceeds gross fee.")
            update.update(fee_heads=fees,gross_fee=gross,discount=discount,total_fee=round(gross-discount,2))
            candidate.update(update)
            update["balance_fee"]=sum(sum(r.values()) for r in ledger(candidate).values())/100
        update.update(concession_values(request.form,category,discount,session.get("role"),session["user"],old))
        metadata,blobs=document_state(request.form,request.files,old.get("admission_documents",{}),sc["school_id"],adm,session["user"],session.get("role"))
        update["admission_documents"]=metadata
        upload=request.files.get("photo")
        if upload and upload.filename: update["photo"]=save_photo(db.students_photos,upload,adm)
        elif request.form.get("remove_photo")=="1": update["photo"]=None
        if blobs: db.admission_document_blobs.insert_many(blobs)
        password=""
        if confirming:
            password=str(100000+secrets.randbelow(900000))
            update["password_hash"]=generate_password_hash(password)
        update["updated_at"]=datetime.now(timezone.utc)
        update["updated_at_ist"]=update["updated_at"].astimezone(timezone(timedelta(hours=5,minutes=30))).isoformat(timespec="seconds")
        version=old.get("fee_version")
        filt={**sc,"status":old["status"],"_id":old["_id"],"fee_version":version if version is not None else {"$exists":False}}
        result=db.student_sessions.update_one(filt,{"$set":update,"$inc":{"fee_version":1}})
        if not result.matched_count: raise ValueError("Record changed. Reload and retry.")
        if confirming:
            return parent_print({**old,**update},password)
        return redirect(url_for(".modify_admission",adm_code=adm,updated=1))
    except (ValueError,KeyError,ArithmeticError,TypeError) as e:
        return show(adm,str(e)),400
    except PyMongoError:
        return "Database operation failed. Check the record before retrying.",503

@student_crud_bp.get("/documents/<adm_code>/<document_key>")
def download_document(adm_code,document_key):
    db,sc=context()
    if document_key not in dict(DOCUMENT_TYPES) or document_key=="student_photo": abort(404)
    student=find_student(adm_code)
    if not student: abort(404)
    file_id=student.get("admission_documents",{}).get(document_key,{}).get("file_id")
    if not file_id: abort(404)
    blob=db.admission_document_blobs.find_one({"_id":file_id,"school_id":sc["school_id"],"adm_code":student["adm_code"],"document_key":document_key})
    if not blob: abort(404)
    ext=blob.get("extension")
    if ext not in ("pdf","jpg","png","webp"): abort(404)
    response=send_file(BytesIO(bytes(blob["data"])),mimetype=blob["content_type"],as_attachment=True,
        download_name=document_key+"."+ext,max_age=0)
    response.headers.update({"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff","Content-Security-Policy":"sandbox"})
    return response

@student_crud_bp.route('/print/<adm_code>')
def print_admission(adm_code):
    student = find_student(adm_code)
    if not student: abort(404)
    return show(student['adm_code'],printing=True)

@student_crud_bp.route('/')
@student_crud_bp.route('/home')
def home():
    if session.get('role')=='clerk':
        from security_admin import require
        require('student_crud_bp')
    return redirect(url_for('.modify_admission'))

# Registration and modification templates are in templates/admission_modify.html.

@student_crud_bp.after_request
def registration_privacy(response):
    response.headers["Cache-Control"]="private, no-store"
    response.headers["Referrer-Policy"]="no-referrer"
    return response

# ---------------- ACCOUNT > STUDENT COMPLETE DETAILS ----------------
from admission_details import PROFILE_FIELDS, TRANSPORT_PROFILE, OFFICE_PROFILE, FEE_PROFILE

DETAILS_PROFILE_FIELDS=set(PROFILE_FIELDS)|set(TRANSPORT_PROFILE)|set(OFFICE_PROFILE)|set(FEE_PROFILE)|{
    "adm_code","class","sec","status","academic_session","admission_type","transport_stand",
    "transport_charges","bus_number","created_by","created_at_ist","updated_at_ist",
    "source_session","source_class","promotion_outcome"}
DETAILS_PROJECTION={k:1 for k in DETAILS_PROFILE_FIELDS|{
    "photo","admission_documents","fee_heads","fee_payments","gross_fee","discount","total_fee",
    "previous_pending_fee","paid_fee","balance_fee","transport_monthly_due"}}
DETAILS_PROJECTION["_id"]=0


def _details_money(value):
    """Allow incomplete legacy records without displaying invented zero values."""
    if value is None or value == "":
        return None
    try:
        return cents(value)/100
    except (ValueError,TypeError,ArithmeticError):
        return None


def _details_payload(db,sc,student):
    """Expose only intentional profile information, never credential hashes or tokens."""
    profile={k:student.get(k) for k in DETAILS_PROFILE_FIELDS}
    adm=student["adm_code"]
    photo_saved=scoped_photo_available(db.students_photos,student)
    metadata=student.get("admission_documents") or {}
    docs=[]
    for key,label in DOCUMENT_TYPES:
        meta=metadata.get(key) or {}
        file_id=meta.get("file_id")
        if key=="student_photo":
            available=photo_saved
        else:
            available=bool(file_id and db.admission_document_blobs.find_one({
                "_id":file_id,"school_id":sc["school_id"],"adm_code":adm,"document_key":key
            },{"_id":1}))
        docs.append({"key":key,"label":label,"available":available,
                     "missing":bool((file_id or (key=="student_photo" and student.get("photo"))) and not available),
                     "verified":bool(meta.get("verified")),"verified_by":meta.get("verified_by"),
                     "verified_at":meta.get("verified_at"),"uploaded_at":meta.get("uploaded_at")})
    summary={k:_details_money(student.get(k)) for k in (
        "gross_fee","discount","total_fee","previous_pending_fee","paid_fee","balance_fee")}
    heads=[]
    for k,h in (student.get("fee_heads") or {}).items():
        if not isinstance(h,dict): continue
        heads.append({"name":h.get("name") or k,"amount":_details_money(h.get("amount")),
                      "annual":_details_money(h.get("annual"))})
    month_rows=[];ledger_warning=""
    if student.get("fee_heads"):
        try:
            outstanding=ledger(student)
            month_rows=[{"month":month,"balance":sum(values.values())/100} for month,values in outstanding.items()]
            calculated=sum(row["balance"] for row in month_rows)
            if summary["balance_fee"] is not None and abs(summary["balance_fee"]-calculated)>0.005:
                ledger_warning="Stored balance differs from calculated ledger. Review the Student Ledger before collecting fees."
            summary["calculated_balance"]=round(calculated,2)
        except (ValueError,TypeError,KeyError,ArithmeticError):
            ledger_warning="This fee snapshot could not be reconciled. Review Student Ledger before collecting fees."
    else:
        ledger_warning="No fee snapshot is available for this record."
    payments=[]
    for t in (student.get("fee_payments") or []):
        if not isinstance(t,dict): continue
        try:
            amount=cents((t.get("paid") or 0)/100)/100
            fine=cents((t.get("late") or 0)/100)/100
        except (ValueError,TypeError,ArithmeticError):
            amount=fine=None
        months=t.get("months") or []
        payments.append({"receipt_no":t.get("receipt_no"),"date":str(t.get("date_ist") or t.get("date") or ""),
                         "months":", ".join(map(str,months)) if isinstance(months,(list,tuple)) else str(months),
                         "mode":t.get("mode"),"paid":amount,"fine":fine,
                         "cancelled":bool(t.get("is_cancelled") or t.get("status")=="Cancelled")})
    payments.sort(key=lambda t:t["date"],reverse=True)
    return dict(student=profile,docs=docs,photo_saved=photo_saved,summary=summary,heads=heads,
                month_rows=month_rows,ledger_warning=ledger_warning,payments=payments[:50],
                payment_count=len(payments))


@student_crud_bp.get("/complete-details")
def complete_details():
    db,sc=context()
    q=request.args.get("q","").strip()[:100]
    adm=request.args.get("adm_code","").strip().upper()[:100]
    query_scope={**sc,"status":{"$in":list(EDITABLE_STATES)}}
    student=None;matches=[];message="";truncated=False
    if adm:
        student=db.student_sessions.find_one({**query_scope,"adm_code":adm},DETAILS_PROJECTION)
        if not student: message="Student not found in the active academic session."
    elif q:
        # Exact admission code wins; partial name/code searches return a selection list.
        student=db.student_sessions.find_one({**query_scope,"adm_code":q.upper()},DETAILS_PROJECTION)
        if not student:
            search={"$regex":re.escape(q),"$options":"i"}
            matches=list(db.student_sessions.find({**query_scope,"$or":[{"student_name":search},{"adm_code":search}]},
                    {"_id":0,"adm_code":1,"student_name":1,"class":1,"sec":1,"status":1})
                    .sort([("student_name",1),("adm_code",1)]).limit(51))
            truncated=len(matches)>50
            matches=matches[:50]
            if len(matches)==1:
                student=db.student_sessions.find_one({**query_scope,"adm_code":matches[0]["adm_code"]},DETAILS_PROJECTION)
                if not student: message="The selected record is no longer available."
            elif not matches: message="No matching student found. Try a different name or admission code."
    details=_details_payload(db,sc,student) if student else None
    return render_template("student_complete_details.html",year=sc["academic_session"],q=q or adm,
        details=details,matches=matches,message=message,truncated=truncated,**template_context())


@student_crud_bp.get("/complete-details/photo/<adm_code>")
def complete_details_photo(adm_code):
    db,sc=context()
    student=db.student_sessions.find_one({**sc,"status":{"$in":list(EDITABLE_STATES)},"adm_code":adm_code.strip().upper()},
                                          {"adm_code":1,"photo":1,"school_id":1})
    if not student or not student.get("photo"): abort(404)
    return scoped_photo_response(db.students_photos,student,download=request.args.get("download")=="1")
