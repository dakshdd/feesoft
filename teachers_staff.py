"""Teacher & Staff Employee Master. Existing routes and payroll keys retained."""
import json
import os
import re
import secrets
from datetime import datetime,timezone,timedelta
from io import BytesIO
from flask import Blueprint,request,render_template,redirect,url_for,flash,session,abort,send_file
from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError,DuplicateKeyError
from werkzeug.security import generate_password_hash
from db import teachers_collection,users_collection,counters_collection
from student_photo_store import save_photo
from employee_staff_details import (GROUPS,FIELDS,CHOICES,DOCUMENTS,PRIVATE_FIELDS,REQUIRED,profile,prepare_docs,mask,date_input)

teachers_staff_bp=Blueprint("teachers_staff_bp",__name__)
SUBJECTS=["English","Hindi","Mathematics","Science","EVS","Social Studies","Social Science","Computer","Punjabi","Sanskrit","General Knowledge","Drawing","Physical Education","Music","Other"]
CLASSES=["NURSERY","LKG","UKG","1st","2nd","3rd","4th","5th","6th","7th","8th","9th","10th","11th","12th"]
SECTIONS=["A","B","C","D","E"]
IST=timezone(timedelta(hours=5,minutes=30))
PUBLIC_FIELDS={k:1 for k,_,_ in FIELDS}
PUBLIC_FIELDS.update({k:1 for k in ("_id","employee_code","school_id","username","photo","staff_documents","profile_version","created_by","created_at_ist","updated_at_ist")})


def admin_required():
    if session.get("role")!="admin" or not session.get("user"):return False
    from security_admin import super_admin
    return super_admin()


def context():
    if not admin_required():abort(403)
    school=session.get("school_id") or "SCHOOL001"
    # Existing school installation used SCH001 for legacy teacher records.
    ids=[school,"SCH001"] if school=="SCHOOL001" else [school]
    return teachers_collection.database,school,{"school_id":{"$in":ids}}


def csrf():
    return session.setdefault("employee_staff_csrf",secrets.token_urlsafe(32))


def verify():
    if not secrets.compare_digest(session.get("employee_staff_csrf","!"),request.form.get("csrf","")):abort(403)


def object_id(value):
    if not ObjectId.is_valid(value):abort(404)
    return ObjectId(value)


def record(oid,scope):
    item=teachers_collection.find_one({**scope,"_id":oid},PUBLIC_FIELDS)
    if not item:abort(404)
    return item


def unique_order(values):
    return list(dict.fromkeys(str(v) for v in values if v))


def options(db,school):
    classes=[];subjects=[]
    try:
        with open(os.path.join(os.path.dirname(__file__),"fee_data.json"),encoding="utf-8") as f:
            legacy=json.load(f)
            if school=="SCHOOL001" and isinstance(legacy,dict):classes.extend(legacy.keys())
    except (OSError,ValueError):pass
    active=db.academic_sessions.find_one({"school_id":school,"status":"Active"})
    if active:
        scope={"school_id":school,"academic_session":active["session_name"]}
        classes.extend(db.fee_structures.distinct("class_name",scope))
        classes.extend(db.student_sessions.distinct("class",{**scope,"status":"Active"}))
        for row in db.exam_configuration.find({**scope,"kind":"subjects"},{"values":1}):
            subjects.extend(row.get("values") or [])
    return {**CHOICES,"class":unique_order(classes) or CLASSES,"subject":unique_order(subjects+SUBJECTS),"section":SECTIONS}


def linked_user(item,scope):
    if not item:return None
    oid=item["_id"]
    matches=list(users_collection.find({"teacher_id":{"$in":[oid,str(oid)]}}).limit(2))
    if len(matches)>1:raise ValueError("Multiple linked login accounts. Correct the mapping in Security.")
    if matches:
        u=matches[0]
        if u.get("role")!="teacher" or (u.get("school_id") or "SCHOOL001") not in scope["school_id"]["$in"]:
            raise ValueError("Linked login account does not match this school/teacher.")
        return u
    # Legacy mapping only when username/role/school exactly match, and no other link exists.
    username=item.get("username","")
    if not username or username.startswith("__employee_"):return None
    matches=list(users_collection.find({**scope,"username":username,"role":"teacher"}).limit(2))
    if len(matches)>1:raise ValueError("Ambiguous legacy login mapping. Correct it in Security.")
    if matches:
        u=matches[0]
        if u.get("teacher_id") not in (None,"",oid,str(oid)):raise ValueError("Login belongs to a different employee.")
        return u
    return None


def employee_code(school,scope):
    while True:
        counter=counters_collection.find_one_and_update({"_id":"staff_employee_code:"+school},{"$inc":{"seq":1}},upsert=True,return_document=ReturnDocument.AFTER)
        code=f"EMP-{counter['seq']:04d}"
        if not teachers_collection.find_one({**scope,"employee_code":code},{"_id":1}):return code


def login_request(form,data):
    want=form.get("create_login")=="1"
    if not want:return None
    if data["type"]!="Teacher":raise ValueError("Teacher portal login is available only for teaching staff. Other accounts are managed in Security.")
    name=form.get("login_username","").strip()
    password=form.get("login_password","")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,64}",name):raise ValueError("Login username: 3 to 64 letters, numbers, dots, underscores or hyphens.")
    if name.lower().startswith("__employee_"):raise ValueError("This username prefix is reserved.")
    if not 9<=len(password)<=12 or password!=password.strip():raise ValueError("Login password must be 9 to 12 characters without leading/trailing spaces.")
    if password!=form.get("confirm_password",""):raise ValueError("Passwords do not match.")
    if not data.get("class") or not data.get("section"):raise ValueError("Teacher login requires assigned class and section.")
    clash={"username":{"$regex":"^"+re.escape(name)+"$","$options":"i"}}
    if teachers_collection.find_one(clash,{"_id":1}) or users_collection.find_one(clash,{"_id":1}):raise ValueError("Username already exists.")
    return {"username":name,"password_hash":generate_password_hash(password)}


def now_fields(actor):
    now=datetime.now(timezone.utc);return {"updated_at":now,"updated_at_ist":now.astimezone(IST).isoformat(timespec="seconds"),"updated_by":actor}


def doc_rows(db,item):
    result=[]
    for key,label in DOCUMENTS:
        meta=(item.get("staff_documents") or {}).get(key,{})
        bid=meta.get("file_id")
        available=bool(bid and db.staff_document_blobs.find_one({"_id":bid,"school_id":item.get("school_id"),"staff_id":str(item.get("_id")),"document_key":key},{"_id":1}))
        result.append({"key":key,"label":label,"available":available,"missing":bool(bid and not available),"verified":bool(meta.get("verified")),"verified_by":meta.get("verified_by"),"uploaded_at":meta.get("uploaded_at")})
    return result


def render_employee(db,school,scope,item=None,mode="add",error="",values=None):
    item=item or {}
    account=None;account_error=""
    if item:
        try:
            u=linked_user(item,scope)
            if u:account={"username":u["username"],"active":u.get("active",True) is not False and str(u.get("status","")).lower() not in ("inactive","disabled")}
        except ValueError as e:account_error=str(e)
    data=dict(item)
    data.update({k:v for k,v in (values or {}).items() if k in {field[0] for field in FIELDS}|{"create_login","login_username"}})
    # Never render typed password, hash, or reserved internal identifiers.
    data.pop("login_password",None);data.pop("confirm_password",None);data.pop("password_hash",None)
    data.setdefault("status","Active")
    return render_template("employee_staff_form.html",mode=mode,data=data,groups=GROUPS,choices=options(db,school),required=REQUIRED,
        private_fields=PRIVATE_FIELDS,mask=mask,date_input=date_input,docs=doc_rows(db,item),
        account=account,account_error=account_error,csrf=csrf(),error=error,school_id=school,
        photo_saved=bool(item.get("photo") and db.staff_photos.find_one({"_id":str(item["_id"])},{"_id":1})))


@teachers_staff_bp.get("/teachers-staff")
def teachers_staff():
    db,school,scope=context()
    q=request.args.get("q","").strip()[:100];kind=request.args.get("type","");status=request.args.get("status","")
    query=dict(scope)
    if kind in CHOICES["type"]:query["type"]=kind
    if status in CHOICES["status"]:query["status"]=status
    if q:
        search={"$regex":re.escape(q),"$options":"i"}
        query["$or"]=[{k:search} for k in ("name","employee_code","mobile","designation")]
    projection={k:1 for k in ("name","employee_code","type","designation","department","mobile","qualification","subject","class","section","joining_date","salary","status")}
    rows=list(teachers_collection.find(query,projection).sort([("name",1),("_id",1)]).limit(201))
    return render_template("employee_staff_list.html",rows=rows[:200],truncated=len(rows)>200,q=q,kind=kind,status=status,csrf=csrf(),school_id=school,
        total=teachers_collection.count_documents(scope),active=teachers_collection.count_documents({**scope,"status":"Active"}))


@teachers_staff_bp.route("/teachers-staff/add",methods=["GET","POST"])
def add_teacher():
    db,school,scope=context()
    if request.method=="GET":return render_employee(db,school,scope)
    if request.content_length and request.content_length>20*1024*1024:abort(413)
    verify()
    try:
        data=profile(request.form,choices=options(db,school))
        login=login_request(request.form,data)
        oid=ObjectId();ident=str(oid)
        docs,blobs=prepare_docs(request.form,request.files,{},school,ident,session["user"])
        code=employee_code(school,scope)
        photo=request.files.get("photo")
        photo_path=save_photo(db.staff_photos,photo,ident) if photo and photo.filename else None
        if blobs:db.staff_document_blobs.insert_many(blobs)
        stamps=now_fields(session["user"])
        item={**data,**stamps,"_id":oid,"school_id":school,"employee_code":code,
              "username":login["username"] if login else "__employee_"+ident,"photo":photo_path,"staff_documents":docs,
              "profile_version":0,"created_at_ist":stamps["updated_at_ist"],"created_by":session["user"]}
        teachers_collection.insert_one(item)
        if login:
            try:
                users_collection.insert_one({**login,"role":"teacher","teacher_name":data["name"],"class_id":data["class"],"sec_id":data["section"],
                    "school_id":school,"active":data["status"]=="Active","teacher_id":oid,"auth_revision":secrets.token_hex(16)})
            except DuplicateKeyError:
                # Keep the personnel record; never attach it to somebody else's account.
                teachers_collection.update_one({"_id":oid,"school_id":school},{"$set":{"username":"__employee_"+ident}})
                flash("Employee saved, but login username was taken. Create the teacher login from this employee's Edit screen.","warning")
                return redirect(url_for(".edit_teacher",id=ident))
            except PyMongoError:
                flash("Employee saved. Login creation could not be confirmed; inspect the employee and Security before retrying.","warning")
                return redirect(url_for(".edit_teacher",id=ident))
        flash("Employee added successfully.","success")
        return redirect(url_for(".view_teacher",id=ident))
    except (ValueError,KeyError,TypeError) as e:
        return render_employee(db,school,scope,error=str(e),values=request.form.to_dict()),400
    except PyMongoError:
        return "Database operation failed. Check the employee list before retrying.",503


@teachers_staff_bp.route("/teachers-staff/edit/<id>",methods=["GET","POST"])
def edit_teacher(id):
    db,school,scope=context();oid=object_id(id);old=record(oid,scope)
    if request.method=="GET":return render_employee(db,school,scope,old,"edit")
    if request.content_length and request.content_length>20*1024*1024:abort(413)
    verify()
    try:
        if request.form.get("profile_version")!=str(old.get("profile_version",0)):raise ValueError("Employee record changed. Reload and retry.")
        data=profile(request.form,old,options(db,school))
        u=linked_user(old,scope)
        login=None
        if u and request.form.get("create_login")=="1":raise ValueError("An account is already linked. Use Security for password or username changes.")
        if not u:
            login=login_request(request.form,data)
            # Avoid creating a second account if an uncertain legacy username belongs to a different user.
            if login and old.get("school_id")!=school:
                raise ValueError("This legacy employee uses SCH001. Review the school/account mapping in Security before creating a new login.")
            if login and old.get("username") and not old["username"].startswith("__employee_") and users_collection.find_one({"username":old["username"]},{"_id":1}):
                raise ValueError("Existing username mapping requires review in Security before creating a login.")
        if u and data["status"]=="Active" and data["type"]=="Teacher" and (not data["class"] or not data["section"]):
            if data["class"]!=old.get("class") or data["section"]!=old.get("section"):raise ValueError("Linked teacher login requires class and section.")
        docs,blobs=prepare_docs(request.form,request.files,old.get("staff_documents",{}),old["school_id"],str(oid),session["user"])
        update={**data,**now_fields(session["user"]),"staff_documents":docs}
        if not old.get("employee_code"):update["employee_code"]=employee_code(school,scope)
        upload=request.files.get("photo")
        if upload and upload.filename:update["photo"]=save_photo(db.staff_photos,upload,str(oid))
        elif request.form.get("remove_photo")=="1":update["photo"]=None
        if blobs:db.staff_document_blobs.insert_many(blobs)
        if login:update["username"]=login["username"]
        oldver=old.get("profile_version")
        filt={**scope,"_id":oid,"profile_version":oldver if oldver is not None else {"$exists":False}}
        disable=bool(u and (data["status"]=="Inactive" or (old.get("type")=="Teacher" and data["type"]=="Staff")))
        if disable:
            disabled=users_collection.update_one({"_id":u["_id"],"role":"teacher","school_id":u.get("school_id")},{"$set":{"active":False,"auth_revision":secrets.token_hex(16)}})
            if not disabled.matched_count:raise ValueError("The linked account changed. Reload and check Security before saving.")
        result=teachers_collection.update_one(filt,{"$set":update,"$inc":{"profile_version":1}})
        if not result.matched_count:raise ValueError("Employee record changed. Reload and retry.")
        if login:
            try:
                users_collection.insert_one({**login,"role":"teacher","teacher_name":data["name"],"class_id":data["class"],"sec_id":data["section"],"school_id":old["school_id"],"active":data["status"]=="Active","teacher_id":oid,"auth_revision":secrets.token_hex(16)})
            except DuplicateKeyError:
                teachers_collection.update_one({"_id":oid,"username":login["username"]},{"$set":{"username":old.get("username") or "__employee_"+str(oid)}})
                flash("Profile saved, but the login username was taken. Try another username.","warning")
                return redirect(url_for(".edit_teacher",id=id))
            except PyMongoError:
                flash("Profile saved, but login creation could not be confirmed. Review Security before retrying.","warning")
                return redirect(url_for(".edit_teacher",id=id))
        elif u:
            # Update assignment only; never overwrite password, username, grants, or re-enable a disabled account.
            sync={"teacher_name":data["name"],"class_id":data["class"],"sec_id":data["section"],"teacher_id":oid}
            if disable:sync["active"]=False
            if disable or data["class"]!=u.get("class_id") or data["section"]!=u.get("sec_id"):
                sync["auth_revision"]=secrets.token_hex(16)
            try:
                synced=users_collection.update_one({"_id":u["_id"],"role":"teacher","school_id":u.get("school_id")},{"$set":sync})
                if not synced.matched_count:raise ValueError("Linked account changed.")
            except (PyMongoError,ValueError):
                flash("Profile saved; account assignment/status could not be synchronized. Review Security.","warning")
                return redirect(url_for(".edit_teacher",id=id))
        flash("Employee updated successfully.","success")
        return redirect(url_for(".view_teacher",id=id))
    except (ValueError,KeyError,TypeError) as e:
        return render_employee(db,school,scope,old,"edit",str(e),request.form.to_dict()),400
    except PyMongoError:
        return "Database operation failed. Check employee and Security before retrying.",503


@teachers_staff_bp.get("/teachers-staff/view/<id>")
def view_teacher(id):
    db,school,scope=context()
    return render_employee(db,school,scope,record(object_id(id),scope),"view")


@teachers_staff_bp.get("/teachers-staff/print/<id>")
def print_teacher(id):
    db,school,scope=context()
    return render_employee(db,school,scope,record(object_id(id),scope),"print")


@teachers_staff_bp.route("/teachers-staff/delete/<id>",methods=["GET","POST"])
def teachers_staff_delete(id):
    # Existing route retained; no destructive GET or hard deletions of payroll-linked staff.
    db,school,scope=context();oid=object_id(id);old=record(oid,scope)
    if request.method!="POST":
        flash("Use the Inactive employment status to retain payroll and attendance history.","warning")
        return redirect(url_for(".edit_teacher",id=id))
    verify()
    try:
        u=linked_user(old,scope)
        # Disable the linked account first so a failure cannot leave an active login for deactivated staff.
        if u:
            result=users_collection.update_one({"_id":u["_id"],"role":"teacher","school_id":u.get("school_id")},{"$set":{"active":False,"auth_revision":secrets.token_hex(16)}})
            if not result.matched_count:raise ValueError("Linked account changed.")
        teachers_collection.update_one({**scope,"_id":oid},{"$set":{"status":"Inactive",**now_fields(session["user"])},"$inc":{"profile_version":1}})
        flash("Employee marked inactive. Records and history retained.","success")
    except (ValueError,PyMongoError):flash("Status change could not be completed; check employee and Security before retrying.","warning")
    return redirect(url_for(".teachers_staff"))


@teachers_staff_bp.get("/teachers-staff/photo/<id>")
def employee_photo(id):
    db,school,scope=context();item=record(object_id(id),scope)
    photo=db.staff_photos.find_one({"_id":str(item["_id"])})
    if not item.get("photo") or not photo or not photo.get("photo"):abort(404)
    return send_file(BytesIO(bytes(photo["photo"])),mimetype="image/jpeg",as_attachment=request.args.get("download")=="1",download_name="employee-photo.jpg",max_age=0)


@teachers_staff_bp.get("/teachers-staff/document/<id>/<key>")
def employee_document(id,key):
    db,school,scope=context();item=record(object_id(id),scope)
    if key not in dict(DOCUMENTS):abort(404)
    bid=(item.get("staff_documents") or {}).get(key,{}).get("file_id")
    if not bid:abort(404)
    blob=db.staff_document_blobs.find_one({"_id":bid,"school_id":item["school_id"],"staff_id":str(item["_id"]),"document_key":key})
    if not blob or blob.get("extension") not in ("pdf","jpg","png","webp"):abort(404)
    response=send_file(BytesIO(bytes(blob["data"])),mimetype=blob["content_type"],as_attachment=True,download_name=key+"."+blob["extension"],max_age=0)
    response.headers["Content-Security-Policy"]="sandbox"
    return response


@teachers_staff_bp.after_request
def privacy(response):
    response.headers.update({"Cache-Control":"private, no-store","Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff"})
    return response
