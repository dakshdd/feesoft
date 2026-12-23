from academic_scope import academic_scope, roster_scope
import os
from datetime import datetime
from pymongo import MongoClient
from db import master_collection, users_collection
from flask import Blueprint, render_template, request, jsonify, session, redirect, url_for, abort
from security_runtime import check_csrf
from student_photo_store import scoped_photo_response

attendance_bp = Blueprint("attendance_bp", __name__)
client = MongoClient(os.getenv("MONGO_URI"))

CLASSES = [
    "Nursery", "LKG", "UKG", "1st", "2nd", "3rd", "4th",
    "5th", "6th", "7th", "8th", "9th", "10th", "11th", "12th"
]
SECTIONS = ["A", "B", "C"]


def attendance_collection():
    return master_collection.database["attendance"]


def get_teacher_details():
    if not session.get("teacher_logged_in"):
        return None, "", ""

    teacher_class = str(session.get("teacher_class", "")).strip()
    teacher_section = str(session.get("teacher_section", "")).strip()

    if teacher_class and teacher_section:
        return {
            "teacher_name": session.get("teacher_name", ""),
            "username": session.get("teacher_username", session.get("user", ""))
        }, teacher_class, teacher_section

    username = session.get("teacher_username", session.get("user", ""))

    if username:
        user = users_collection.find_one({
            "username": username,
            "role": "teacher",
            "active": True
        })

        if user:
            teacher_class = str(user.get("class_id", "")).strip()
            teacher_section = str(user.get("sec_id", "")).strip()

            session["teacher_class"] = teacher_class
            session["teacher_section"] = teacher_section
            session["teacher_name"] = user.get(
                "teacher_name", user.get("username", "")
            )

            return user, teacher_class, teacher_section

    return None, "", ""


# ================= TEACHER ATTENDANCE =================

@attendance_bp.route("/teacher-attendance")
def teacher_attendance():
    if not session.get("teacher_logged_in"):
        return redirect(url_for("teacher_login_bp.teacher_login"))

    user, teacher_class, teacher_section = get_teacher_details()

    if not teacher_class or not teacher_section:
        return "Teacher Class/Section not found. Please login again."

    return render_template(
        "attendance_entry.html",
        classes=[teacher_class],
        sections=[teacher_section],
        teacher=True,
        teacher_class=teacher_class,
        teacher_section=teacher_section,
        today=datetime.now().strftime("%Y-%m-%d")
    )


@attendance_bp.route("/teacher-attendance/students")
def teacher_attendance_students():
    if not session.get("teacher_logged_in"):
        return jsonify([])

    user, student_class, section = get_teacher_details()

    if not student_class or not section:
        return jsonify([])

    students = list(master_collection.database.student_sessions.find(
        {**roster_scope(), "class": student_class, "sec": section},
        {
            "_id": 0,
            "adm_code": 1,
            "student_name": 1,
            "photo": 1,
            "class": 1,
            "sec": 1
        }
    ).sort("adm_code", 1))

    for row in students: row["photo_url"]=url_for(".student_photo",adm_code=row["adm_code"]) if row.get("photo") else ""
    return jsonify(students)


# ================= TEACHER REPORT =================

@attendance_bp.route("/teacher-attendance-report")
def teacher_attendance_report():
    if not session.get("teacher_logged_in"):
        return redirect(url_for("teacher_login_bp.teacher_login"))

    user, teacher_class, teacher_section = get_teacher_details()

    if not teacher_class or not teacher_section:
        return "Teacher Class/Section not found. Please login again."

    month = request.args.get(
        "month",
        datetime.now().strftime("%Y-%m")
    ).strip()

    try:
        year, mon = map(int, month.split("-"))
    except:
        month = datetime.now().strftime("%Y-%m")
        year, mon = map(int, month.split("-"))

    start_date = f"{year:04d}-{mon:02d}-01"

    if mon == 12:
        end_date = f"{year + 1:04d}-01-01"
    else:
        end_date = f"{year:04d}-{mon + 1:02d}-01"

    school_id = session.get("school_id", "SCH001")

    attendance_docs = list(
        attendance_collection().find({
            **academic_scope(),
            "class": teacher_class,
            "section": teacher_section,
            "date": {
                "$gte": start_date,
                "$lt": end_date
            }
        })
    )

    students = list(
        master_collection.database.student_sessions.find({
            **roster_scope(), "class": teacher_class,
            "sec": teacher_section
        }).sort("adm_code", 1)
    )

    report = []

    for student in students:
        adm_code = str(student.get("adm_code", "")).strip()

        present = absent = leave = 0

        for doc in attendance_docs:
            if str(doc.get("adm_code", "")).strip() != adm_code:
                continue

            status = str(doc.get("status", "")).strip().lower()

            if status in ("p", "present"):
                present += 1
            elif status in ("a", "absent"):
                absent += 1
            elif status in ("l", "leave"):
                leave += 1

        total = present + absent + leave
        percentage = round((present * 100) / total, 1) if total else 0

        report.append({
            "adm_code": adm_code,
            "student_name": student.get("student_name", ""),
            "total": total,
            "present": present,
            "absent": absent,
            "leave": leave,
            "percentage": percentage
        })

    return render_template(
        "teacher_attendance_report.html",
        teacher_name=session.get("teacher_name", ""),
        teacher_class=teacher_class,
        teacher_section=teacher_section,
        month=month,
        report=report
    )


# ================= COMMON ATTENDANCE =================

@attendance_bp.route("/attendance_entry")
def attendance_entry():
    if session.get("teacher_logged_in"):
        return redirect(url_for("attendance_bp.teacher_attendance"))

    return render_template(
        "attendance_entry.html",
        classes=CLASSES,
        sections=SECTIONS,
        teacher=False,
        today=datetime.now().strftime("%Y-%m-%d")
    )


@attendance_bp.route("/get_students")
def get_students():
    student_class = request.args.get("class", "").strip()
    section = request.args.get("section", "").strip()
    if session.get("teacher_logged_in"):
        _, student_class, section = get_teacher_details()

    students = list(master_collection.database.student_sessions.find(
        {**roster_scope(), "class": student_class, "sec": section},
        {
            "_id": 0,
            "adm_code": 1,
            "student_name": 1,
            "photo": 1,
            "class": 1,
            "sec": 1
        }
    ).sort("adm_code", 1))

    for row in students: row["photo_url"]=url_for(".student_photo",adm_code=row["adm_code"]) if row.get("photo") else ""
    return jsonify(students)


@attendance_bp.get("/attendance/student-photo/<adm_code>")
def student_photo(adm_code):
    q={**roster_scope(),"adm_code":adm_code}
    if session.get("role")=="teacher":
        _,cls,sec=get_teacher_details()
        if not cls or not sec:abort(403)
        q.update({"class":cls,"sec":sec})
    elif session.get("role")!="admin":abort(403)
    student=master_collection.database.student_sessions.find_one(q)
    if not student:abort(404)
    return scoped_photo_response(master_collection.database.students_photos,student)

# ================= SAVE ATTENDANCE =================

@attendance_bp.route("/save_attendance", methods=["POST"])
def save_attendance():
    check_csrf()
    from security_admin import require
    if session.get("role")=="teacher":
        require("attendance","add"); require("attendance","edit")
    data = request.json or {}
    date = str(data.get("date", "")).strip()

    if session.get("teacher_logged_in"):
        user, student_class, section = get_teacher_details()
    else:
        student_class = str(data.get("class", "")).strip()
        section = str(data.get("section", "")).strip()

    if not date:
        return jsonify({
            "success": False,
            "message": "Date is required."
        }), 400

    if not student_class or not section:
        return jsonify({
            "success": False,
            "message": "Teacher Class/Section not found. Please login again."
        }), 400

    school_id = session.get("school_id", "SCH001")
    att_col = attendance_collection()
    saved = 0

    for stu in data.get("students", []):
        adm_code = str(stu.get("adm_code", "")).strip()

        student = master_collection.database.student_sessions.find_one({**roster_scope(), "adm_code":adm_code,"class":student_class,"sec":section})
        if not student or stu.get("status") not in ("P","A","L","Present","Absent","Leave","present","absent","leave"):
            continue

        att_col.update_one(
            {
                **academic_scope(),
                "date": date,
                "adm_code": adm_code
            },
            {
                "$set": {
                    **academic_scope(),
                    "date": date,
                    "class": student_class,
                    "section": section,
                    "adm_code": adm_code,
                    "student_name": student.get("student_name", ""),
                    "status": stu.get("status", "")
                }
            },
            upsert=True
        )

        saved += 1

    return jsonify({
        "success": True,
        "message": "Attendance Saved Successfully",
        "count": saved
    })


# ================= LOAD ATTENDANCE =================

@attendance_bp.route("/load_attendance")
def load_attendance():
    date = request.args.get("date", "").strip()

    if session.get("teacher_logged_in"):
        user, student_class, section = get_teacher_details()
    else:
        student_class = request.args.get("class", "").strip()
        section = request.args.get("section", "").strip()

    records = list(attendance_collection().find(
        {
            **academic_scope(),
            "date": date,
            "class": student_class,
            "section": section
        },
        {
            "_id": 0,
            "adm_code": 1,
            "status": 1
        }
    ))

    return jsonify(records)


# ================= ADMIN VIEW =================

@attendance_bp.route("/admin_attendance")
def admin_attendance():
    return render_template(
        "attendance_view.html",
        classes=CLASSES,
        sections=SECTIONS,
        today=datetime.now().strftime("%Y-%m-%d")
    )


@attendance_bp.route("/attendance_view_data")
def attendance_view_data():
    if session.get("role") != "admin": abort(403)
    date = request.args.get("date", "").strip()
    student_class = request.args.get("class", "").strip()
    section = request.args.get("section", "").strip()

    records = list(attendance_collection().find(
        {
            **academic_scope(),
            "date": date,
            "class": student_class,
            "section": section
        },
        {
            "_id": 0,
            "adm_code": 1,
            "student_name": 1,
            "status": 1
        }
    ).sort("adm_code", 1))

    return jsonify(records)


# ================= ADMIN MONTHLY REPORT =================

@attendance_bp.route("/admin_attendance_report")
def admin_attendance_report():
    return render_template(
        "admin_attendance_report.html",
        classes=CLASSES,
        sections=SECTIONS
    )


# ================= MONTHLY API =================

@attendance_bp.route("/monthly_attendance_data")
def monthly_attendance_data():
    month = request.args.get("month", "").strip()
    student_class = request.args.get("class", "").strip()
    section = request.args.get("section", "").strip()

    if session.get("teacher_logged_in"):
        _, student_class, section = get_teacher_details()

    if not month or not student_class or not section:
        return jsonify([])

    query = {
        **academic_scope(),
        "date": {"$regex": f"^{month}"},
        "class": student_class,
        "section": section
    }

    records = list(
        attendance_collection().find(
            query,
            {
                "_id": 0,
                "date": 1,
                "adm_code": 1,
                "student_name": 1,
                "status": 1
            }
        ).sort([
            ("adm_code", 1),
            ("date", 1)
        ])
    )

    return jsonify(records)

# Staff attendance: separate from student attendance.
from db import teachers_collection
from flask import abort, Response, flash
from datetime import date as staff_date, timedelta, timezone
import csv, io, secrets, hmac
from staff_leave import (STAFF_STATUSES, bounds as leave_bounds, key as leave_key,
                         policy as leave_policy, entitlement as leave_entitlement,
                         leave_records, breakdown as leave_breakdown, save_defaults,
                         save_entitlement, reset_entitlement, validate_attendance_leave_changes)


def staff_leave_balance(school, ids):
    """Active academic session; one entitlement record per employee and session."""
    db=teachers_collection.database
    sc=leave_key(academic_scope())
    # academic_scope already resolves school from the signed-in session.
    if sc['school_id']!=school:abort(403)
    token=session.setdefault('staff_csrf',secrets.token_hex(32))
    source=request.form if request.method=='POST' else request.args
    kind=source.get('type','')
    if kind not in ('','Teacher','Staff'):abort(400)
    query={'school_id':{'$in':ids},'status':{'$ne':'Inactive'}}
    if kind:query['type']=kind
    people=list(teachers_collection.find(query,{'name':1,'type':1}).sort('name',1))
    roster={str(p['_id']):p for p in people}
    sid=source.get('staff_id','')
    selected=sid if sid in roster else next(iter(roster),'')
    error=''
    if request.method=='POST':
        got=request.form.get('csrf','')
        if not got.isascii() or not hmac.compare_digest(token,got):abort(403)
        try:
            action=request.form.get('action','')
            if action=='defaults':
                save_defaults(db,sc,request.form.get('cl_days'),request.form.get('sl_days'),
                              request.form.get('excess_rule'),session['user'])
            elif action in ('employee','reset'):
                if sid not in roster:raise ValueError('Select an active employee.')
                if action=='employee':
                    save_entitlement(db,sc,sid,request.form.get('cl_days'),request.form.get('sl_days'),session['user'])
                else:reset_entitlement(db,sc,sid)
            else:raise ValueError('Invalid leave action.')
            flash('Leave entitlement saved.','success')
            return redirect(url_for('attendance_bp.staff_attendance',mode='leave',type=kind,staff_id=selected))
        except (ValueError,ArithmeticError) as exc:error=str(exc)
    settings=leave_policy(db,sc)
    overrides={r['staff_id']:r for r in db.staff_leave_entitlements.find(sc)}
    start,end=leave_bounds(sc['academic_session'])
    by_staff={}
    for r in leave_records(db,sc):
        if str(r.get('staff_id')) in roster:
            by_staff.setdefault(str(r['staff_id']),[]).append(r)
    rows=[]
    for id,p in roster.items():
        ent=leave_entitlement(db,sc,id,settings,overrides)
        summary=leave_breakdown(by_staff.get(id,[]),ent,start,end)
        rows.append({'id':id,'name':p.get('name',''),'type':p.get('type',''),
                     'source':ent['source'],**summary})
    ent=leave_entitlement(db,sc,selected,settings,overrides) if selected else {
        'cl_days':settings['cl_days'],'sl_days':settings['sl_days'],'source':'Default'}
    if request.args.get('export')=='csv' and request.method=='GET':
        out=io.StringIO();w=csv.writer(out)
        w.writerow(['Name','Type','Entitlement Source','CL Entitlement','CL Taken','CL Paid','CL Remaining',
                    'CL Excess','SL Entitlement','SL Taken','SL Paid','SL Remaining','SL Excess','LWP','Total Unpaid Leave'])
        def safe(x):return "'"+x if isinstance(x,str) and x.startswith(('=','+','-','@','\t','\r')) else x
        fields=('name','type','source','cl_entitlement','cl_annual_taken','cl_annual_paid','cl_remaining','cl_annual_excess',
                'sl_entitlement','sl_annual_taken','sl_annual_paid','sl_remaining','sl_annual_excess','annual_lwp','annual_unpaid_leave_days')
        for r in rows:w.writerow([safe(r[f]) for f in fields])
        return Response('\ufeff'+out.getvalue(),mimetype='text/csv',
                        headers={'Content-Disposition':'attachment; filename=staff-leave-balance.csv'})
    return render_template('staff_leave_balance.html',year=sc['academic_session'],start=start,end=end,
                           kind=kind,rows=rows,roster=roster,sid=selected,ent=ent,
                           settings=settings,token=token,error=error)


@attendance_bp.route('/staff-attendance/<mode>', methods=['GET', 'POST'])
def staff_attendance(mode):
    if not session.get('user') or session.get('role') != 'admin':
        abort(403)
    if mode not in ('entry', 'daily', 'monthly','leave'):
        abort(404)
    school = session.get('school_id') or 'SCHOOL001'
    # Legacy staff master uses SCH001 for this single-school installation.
    ids = [school, 'SCH001'] if school == 'SCHOOL001' else [school]
    if mode=='leave':return staff_leave_balance(school,ids)
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    source=request.form if request.method=='POST' else request.values
    day = source.get('date', today.isoformat())
    month = source.get('month', today.strftime('%Y-%m'))
    kind = source.get('type', '')
    try:
        d = staff_date.fromisoformat(day)
        start = datetime.strptime(month, '%Y-%m').date()
        if day != d.isoformat() or month != start.strftime('%Y-%m') or kind not in ('', 'Teacher', 'Staff'):
            raise ValueError()
    except ValueError:
        abort(400)
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    col = teachers_collection.database['staff_attendance']
    people = list(teachers_collection.find({'school_id': {'$in': ids}}, {'name':1,'type':1,'status':1,'joining_date':1}).sort('name',1))
    roster = {str(p['_id']): p for p in people if p.get('status') != 'Inactive' and (not p.get('joining_date') or p['joining_date'] <= day) and (not kind or p.get('type') == kind)}
    statuses = STAFF_STATUSES
    token = session.setdefault('staff_csrf', secrets.token_hex(32))
    if request.method == 'POST':
        got=request.form.get('csrf','')
        if mode != 'entry' or not got.isascii() or not hmac.compare_digest(token,got) or d>today:
            abort(400)
        entries = {k[2:]:v for k,v in request.form.items() if k.startswith('s_') and v}
        if any(k not in roster or v not in statuses for k,v in entries.items()):
            abort(400)
        try:
            validate_attendance_leave_changes(teachers_collection.database,school,day,entries)
        except (ValueError,ArithmeticError) as exc:
            flash(str(exc),'danger')
            return redirect(url_for('attendance_bp.staff_attendance',mode=mode,date=day,type=kind))
        col.create_index([('school_id',1),('date',1),('staff_id',1)], unique=True)
        for k,v in entries.items():
            p = roster[k]
            col.update_one({'school_id':school,'date':day,'staff_id':k}, {'$set':{'name':p.get('name',''),'type':p.get('type',''),'status':v,'updated_by':session['user'],'updated_at':datetime.now(timezone.utc)}}, upsert=True)
        flash(f'{len(entries)} staff attendance records saved.','success')
        return redirect(url_for('attendance_bp.staff_attendance',mode=mode,date=day,type=kind))
    query = {'school_id':school,'date':{'$gte':start.isoformat(),'$lt':end.isoformat()} if mode=='monthly' else day}
    if kind: query['type']=kind
    docs = list(col.find(query))
    rows = {}
    if mode != 'monthly':
        rows = {k:dict(id=k,name=p.get('name',''),type=p.get('type',''),status='') for k,p in roster.items()}
    else:
        rows = {str(p['_id']):dict(id=str(p['_id']),name=p.get('name',''),type=p.get('type',''),**{s:0 for s in statuses}) for p in people if p.get('status')!='Inactive' and (not kind or p.get('type')==kind) and (not p.get('joining_date') or p['joining_date']<end.isoformat())}
    for doc in docs:
        k=doc['staff_id']; v=doc.get('status','')
        if mode=='monthly':
            r=rows.setdefault(k,dict(id=k,name=doc.get('name',''),type=doc.get('type',''),**{s:0 for s in statuses}))
            if v in statuses: r[v]+=1
        elif mode=='daily' or k in roster:
            rows.setdefault(k,dict(id=k,name=doc.get('name',''),type=doc.get('type','')))['status']=v
    rows=sorted(rows.values(),key=lambda r:r['name'].casefold())
    if request.args.get('export')=='csv' and mode!='entry':
        out=io.StringIO(); w=csv.writer(out)
        w.writerow(['Name','Type',*statuses.values()] if mode=='monthly' else ['Name','Type','Status'])
        def safe(x): return "'"+x if isinstance(x,str) and x.startswith(('=','+','-','@','\t','\r')) else x
        for r in rows: w.writerow([safe(r['name']),safe(r['type']),*([r[s] for s in statuses] if mode=='monthly' else [statuses.get(r.get('status'),'Not marked')])])
        return Response('\ufeff'+out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=staff-attendance.csv'})
    return render_template('staff_attendance.html',mode=mode,day=day,month=month,kind=kind,rows=rows,statuses=statuses,token=token,today=today.isoformat())
