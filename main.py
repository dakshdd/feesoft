import hashlib
import re
import os
import json
from datetime import datetime, timedelta, timezone
from flask import Flask, render_template, request, redirect, url_for, session, abort
from werkzeug.security import check_password_hash, generate_password_hash

from db import (
    master_collection, counters_collection, transport_collection,
    tran_collection, users_collection, students_collection,
    teachers_collection, get_school
)
from fee_entry import (
    fee_entry_bp, MONTHS as FEE_MONTHS,
    month_detail, month_paid_map
)
from fee_reminder import fee_reminder_bp
from classrpt import classrpt_bp
from student_crud import student_crud_bp
from dailyreport import dailyreport_bp
from defaulter import defaulter_bp
from studledg import studledg_bp
from receipt import receipt_bp
from transport import transport_bp
from feestru import feestru_bp
from app import master_bp
from marks_entry import marks_entry_bp
from report_card import report_card_bp
from studledg_mob import studledg_mob_bp
from teacher_login import teacher_login_bp
from attendance import attendance_bp
from homework import homework_bp
from teachers_staff import teachers_staff_bp
from tc_issue import tc_issue_bp

app = Flask(__name__)
from security_runtime import configure_session, csrf_token, check_csrf, login_attempt, login_success
configure_session(app)
app.permanent_session_lifetime = timedelta(minutes=30)


# ---------------- CLERK ACCESS ----------------
@app.before_request
def restrict_clerk_access():
    if session.get("role") == "clerk":
        allowed = ["dashboard", "home", "logout", "login", "static"]
        blueprints = (
            "master_bp", "fee_entry_bp", "receipt_bp",
            "studledg_bp", "dailyreport_bp", "defaulter_bp", "fee_reminder_bp", "student_crud_bp", "classrpt_bp", "studledg_mob_bp"
        )
        endpoint = request.endpoint or ""
        if endpoint and endpoint not in allowed and not endpoint.startswith(
            tuple(x + "." for x in blueprints)
        ):
            abort(403)


# ---------------- FEE DATA ----------------
def load_fee_data():
    path = os.path.join(os.path.dirname(
        os.path.abspath(__file__)), "fee_data.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception as e:
        print("FEE DATA ERROR:", e)
        return {}


# ---------------- CLASS/SECTION FEE GRAPH ----------------
def get_class_section_fee_graph(students=None):
    from fee_entry import col, scope, ledger
    students = list(col.find(scope())) if students is None else students
    combos = {(str(x.get("class","")), str(x.get("sec",""))) for x in students}
    classes = sorted({c for c, sec in combos if c})
    cls = request.args.get("fee_class","")
    if cls not in classes: cls = classes[0] if classes else ""
    sections = sorted({sec for c, sec in combos if c == cls})
    sec = request.args.get("fee_section","")
    if sec not in sections: sec = sections[0] if sections else ""
    graph = {m: {"month":m[:3],"total":0,"paid":0,"pending":0} for m in FEE_MONTHS}
    for student in students:
        if (str(student.get("class","")),str(student.get("sec",""))) != (cls,sec): continue
        rows = ledger(student)
        for m in FEE_MONTHS:
            graph[m]["pending"] += sum(rows[m].values())
        for t in student.get("fee_payments",[]):
            if t.get("is_cancelled"): continue
            for m, heads in t["allocation"].items():
                if m in graph: graph[m]["paid"] += sum(heads.values())
    for row in graph.values():
        row["total"] = row["paid"] + row["pending"]
        for k in ("total","paid","pending"): row[k] /= 100
    return classes, sections, cls, sec, list(graph.values()) if classes else []


# ---------------- LOGIN ----------------
@app.route("/", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        check_csrf()
        if not username or len(username)>128 or not password or len(password)>512:
            return render_template("login.html", error="Invalid username or password.")
        attempt=login_attempt(users_collection.database,"web-staff",username)
        user = users_collection.find_one({
            "username": {"$regex": f"^{re.escape(username)}$", "$options": "i"}
        })

        valid = False
        if user:
            try:
                valid = check_password_hash(
                    user.get("password_hash", ""), password)
            except Exception:
                valid = False

        from security_admin import account_active, account_version, record_login
        if valid and account_active(user):
            login_success(users_collection.database,attempt)
            session.clear()
            session.permanent = True
            role = user.get("role", "user")

            if role == "teacher":
                session.update({
                    "user": user.get("username", username),
                    "role": "teacher",
                    "account_id": str(user["_id"]),
                    "account_version": account_version(user),
                    "teacher_username": user.get("username", username),
                    "teacher_logged_in": True,
                    "teacher_id": str(user.get("_id")),
                    "teacher_name": user.get("teacher_name", user.get("username", username)),
                    "teacher_class": user.get("class_id", ""),
                    "teacher_section": user.get("sec_id", ""),
                    "school_id": user.get("school_id", "SCHOOL001")
                })
                record_login(user)
                return redirect(url_for("teacher_login_bp.teacher_dashboard"))

            if role in ["admin", "clerk"]:
                session["user"] = user.get("username", username)
                session["role"] = role
                session["account_id"] = str(user["_id"])
                session["account_version"] = account_version(user)
                session["school_id"] = user.get("school_id") or "SCHOOL001"
                record_login(user)
                return redirect(url_for("dashboard"))

        return render_template("login.html", error="Invalid username or password.")
    return render_template("login.html")


# ---------------- DASHBOARD ----------------
@app.route("/dashboard")
def dashboard():
    if "user" not in session or session.get("role") not in ["admin", "clerk"]:
        return redirect(url_for("login"))
    return render_template("base.html", role=session.get("role"), school=get_school(session.get("school_id") or "SCHOOL001"))


# ---------------- TODAY ATTENDANCE (read only) ----------------
def dashboard_attendance(today):
    school = session.get("school_id") or "SCHOOL001"
    ids = [school, "SCH001"] if school == "SCHOOL001" else [school]
    day = today.isoformat()
    def summarize(roster, records, field):
        aliases = {"P":"P", "PRESENT":"P", "A":"A", "ABSENT":"A", "L":"L", "LEAVE":"L", "HD":"HD", "HALF DAY":"HD", "H":"H", "HOLIDAY":"H"}
        if field == "staff_id":
            aliases.update({"CL":"L","SL":"L","LWP":"L","CASUAL LEAVE":"L","SICK LEAVE":"L","LEAVE WITHOUT PAY":"L"})
        result = dict(total=len(roster), P=0, A=0, L=0, HD=0, H=0)
        marked = {}
        for row in records:
            key = str(row.get(field, "")).strip()
            status = aliases.get(str(row.get("status", "")).strip().upper())
            if key in roster and status:
                marked[key] = status
        for status in marked.values():
            result[status] += 1
        result["unmarked"] = len(roster) - len(marked)
        result["rate"] = round(100 * result["P"] / len(roster), 1) if roster else 0
        return result
    from fee_entry import col, scope
    students = {str(r.get("adm_code", "")).strip() for r in col.find(scope(), {"adm_code":1})} - {"", "None"}
    staff = {str(r["_id"]) for r in teachers_collection.find({"school_id":{"$in":ids},"status":{"$ne":"Inactive"}}, {"joining_date":1}) if not r.get("joining_date") or str(r["joining_date"])[:10] <= day}
    student_records = master_collection.database["attendance"].find({"school_id":school,"date":day,"$or":[{"academic_session":scope()["academic_session"]},{"academic_session":{"$exists":False}}]})
    staff_records = teachers_collection.database["staff_attendance"].find({"school_id":school,"date":day})
    return summarize(students, student_records, "adm_code"), summarize(staff, staff_records, "staff_id")

# ---------------- WELCOME ----------------
@app.route("/welcome")
def home():
    if "user" not in session:
        return redirect(url_for("login"))

    from fee_entry import col, scope, ledger, YEAR, IST
    from flask import abort
    if session.get("role") not in ("admin","clerk"): abort(403)
    key = scope()
    students = list(col.find(key))
    total_students = len(students)
    male_count = sum(str(x.get("gender","")).lower()=="male" for x in students)
    female_count = sum(str(x.get("gender","")).lower()=="female" for x in students)
    new_admissions = sum(x.get("admission_type") == "New" for x in students)
    today = datetime.now(IST).date()
    modes = dict.fromkeys(("Cash","Online","UPI","Cheque"),0)
    fine_today = fee_today = previous = pending = 0
    head_totals = {}
    errors = []
    valid = []
    for student in students:
        try:
            rows = ledger(student)
            pending += sum(sum(r.values()) for r in rows.values())
            previous += sum(rows["Previous Pending"].values())
            valid.append(student)
        except (ValueError, ArithmeticError, KeyError, TypeError):
            errors.append(str(student.get("adm_code","?")))
        for t in student.get("fee_payments",[]):
            if t.get("is_cancelled"): continue
            for k,v in t["heads"].items():
                label = t.get("labels",{}).get(k,k)
                head_totals[label] = head_totals.get(label,0)+v
            dt = t.get("date")
            if isinstance(dt,datetime) and dt.date()==today:
                fee_today += t["paid"]
                fine_today += t["late"]
                mode = t.get("mode","Other")
                modes[mode] = modes.get(mode,0)+t["paid"]+t["late"]
    classes, sections, selected_class, selected_section, fee_graph = get_class_section_fee_graph(valid)
    student_today, staff_today = dashboard_attendance(today) if session.get("role")=="admin" else (None,None)
    return render_template("welcome.html", school=get_school(key["school_id"]),
        academic_year=str(YEAR), total_students=total_students, male_count=male_count,
        female_count=female_count, new_admissions=new_admissions,
        male_percent=round(100*male_count/total_students,1) if total_students else 0,
        female_percent=round(100*female_count/total_students,1) if total_students else 0,
        new_admissions_percent=round(100*new_admissions/total_students,1) if total_students else 0,
        total_employees=teachers_collection.count_documents({"school_id":key["school_id"],"status":{"$ne":"Inactive"}}),
        student_today=student_today,staff_today=staff_today,
        today_cash_collection=modes["Cash"]/100,today_online_collection=(modes["Online"]+modes["UPI"])/100,
        today_fee_collection=(fee_today+fine_today)/100,
        payment_modes={k:v/100 for k,v in modes.items()}, today_fine=fine_today/100,
        today_fee_only=fee_today/100, previous_pending=previous/100,total_pending=pending/100,
        head_totals={k:v/100 for k,v in head_totals.items()}, ledger_errors=errors,
        fee_classes=classes,fee_sections=sections,selected_fee_class=selected_class,
        selected_fee_section=selected_section,fee_graph=fee_graph)


# ---------------- LOGOUT ----------------
@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------- CREATE USER ----------------
@app.route("/create_user", methods=["GET", "POST"])
def create_user():
    if "user" not in session or session.get("role") != "admin":
        return redirect(url_for("login"))

    fee_data = load_fee_data()
    classes = list(fee_data.keys())

    if request.method == "POST":
        check_csrf()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        role = request.form.get("role", "")

        def page_error(message):
            return render_template("create_user.html", error=message,
                                   fee_data=fee_data, classes=classes)

        if not username or not password:
            return page_error("Username and password required!")
        if role not in ["admin", "teacher", "parent", "clerk"]:
            return page_error("Invalid role!")
        if users_collection.find_one({
            "username": {"$regex": f"^{re.escape(username)}$", "$options": "i"}
        }):
            return page_error("User already exists!")

        doc = {
            "username": username,
            "password_hash": generate_password_hash(password),
            "role": role,
            "school_id": session.get("school_id") or "SCHOOL001"
        }

        if role == "teacher":
            cls = request.form.get("class_id", "").strip()
            sec = request.form.get("sec_id", "").strip()
            if cls not in fee_data or sec not in ["A", "B", "C"]:
                return page_error("Please select valid class and section!")
            doc.update({"class_id": cls, "sec_id": sec})

        elif role == "parent":
            adm = request.form.get("adm_code", "").strip()
            if not adm:
                return page_error("Admission Code required!")
            doc["adm_code"] = adm

        users_collection.insert_one(doc)
        return render_template(
            "create_user.html",
            success=f"User '{username}' created successfully!",
            fee_data=fee_data, classes=classes
        )

    return render_template("create_user.html", fee_data=fee_data, classes=classes)


# ---------------- RESET PASSWORD ----------------
@app.route("/reset_password", methods=["GET", "POST"])
def reset_password():
    if "user" not in session or session.get("role") != "admin":
        return redirect(url_for("login"))

    if request.method == "POST":
        check_csrf()
        adm = request.form.get("adm_code", "").strip()
        password = request.form.get("new_password", "")
        if not adm or not password:
            return render_template("reset_password.html",
                                   error="Admission code and new password required!")

        from fee_entry import col, scope
        student = col.find_one({**scope(), "adm_code": adm})
        if not student:
            return render_template("reset_password.html",
                                   error="Admission code not found!")

        col.update_one(
            {**scope(), "_id": student["_id"]},
            {"$set": {"password_hash": generate_password_hash(password)}}
        )
        return render_template(
            "reset_password.html",
            success=f"Password reset for Admission {adm}"
        )

    return render_template("reset_password.html")


# ---------------- BLUEPRINTS ----------------
from student_promotion import student_promotion_bp
app.register_blueprint(student_promotion_bp, url_prefix="/student-promotion")
from transport_settings import transport_settings_bp
app.register_blueprint(transport_settings_bp, url_prefix="/transport-settings")
from dynamic_structure import dynamic_structure_bp
app.register_blueprint(dynamic_structure_bp, url_prefix="/dynamic-structure")
from fee_heads import fee_heads_bp
app.register_blueprint(fee_heads_bp, url_prefix="/fee-heads")
from academic_sessions import academic_sessions_bp
app.register_blueprint(academic_sessions_bp, url_prefix="/academic-sessions")
from school_settings import school_settings_bp
app.register_blueprint(school_settings_bp, url_prefix="/school-settings")
app.register_blueprint(fee_reminder_bp, url_prefix="/fee-reminder")
app.register_blueprint(master_bp, url_prefix="/master")
app.register_blueprint(fee_entry_bp, url_prefix="/fee")
app.register_blueprint(feestru_bp, url_prefix="/structure")
app.register_blueprint(transport_bp, url_prefix="/transport")
app.register_blueprint(marks_entry_bp, url_prefix="/marks")
app.register_blueprint(report_card_bp, url_prefix="/reportcard")
app.register_blueprint(receipt_bp, url_prefix="/receipts")
app.register_blueprint(studledg_bp, url_prefix="/studledg")
app.register_blueprint(studledg_mob_bp)
app.register_blueprint(dailyreport_bp, url_prefix="/dailyreport")
app.register_blueprint(defaulter_bp, url_prefix="/defaulter")
app.register_blueprint(student_crud_bp, url_prefix="/mastmodi")
app.register_blueprint(classrpt_bp, url_prefix="/classwise")
app.register_blueprint(teacher_login_bp)
app.register_blueprint(attendance_bp)
app.register_blueprint(homework_bp)
app.register_blueprint(teachers_staff_bp)
app.register_blueprint(tc_issue_bp, url_prefix="/tc")

from school_communication import communication_bp
app.register_blueprint(communication_bp)

from ai_assistant import register_ai
register_ai(app, dashboard_attendance)

from exam_config import bp as exam_config_bp
app.register_blueprint(exam_config_bp)

from mobile_staff import mobile_staff_bp
app.register_blueprint(mobile_staff_bp)

from expense import expense_bp
app.register_blueprint(expense_bp, url_prefix="/expense")

from payroll import payroll_bp
app.register_blueprint(payroll_bp, url_prefix="/payroll")

from library import library_bp
app.register_blueprint(library_bp, url_prefix="/library")

from timetable import timetable_bp
app.register_blueprint(timetable_bp, url_prefix="/timetable")
from backup_restore import backup_bp
app.register_blueprint(backup_bp, url_prefix="/backup")

from security_admin import bp as security_bp, install as install_security
app.register_blueprint(security_bp, url_prefix="/security")
install_security(app)

@app.before_request
def protect_private_uploads():
    # Old raw photo URLs must never serve private images anonymously.
    # Current forms use school/session-scoped photo endpoints instead.
    if request.endpoint == "static":
        name = str((request.view_args or {}).get("filename", "")).replace("\\", "/").lstrip("/")
        import posixpath
        if posixpath.normpath(name).split("/", 1)[0].casefold() == "uploads":
            abort(403)


from direct_upi import bp as direct_upi_bp
app.register_blueprint(direct_upi_bp,url_prefix="/direct-upi")

# DAKSH PASSKEY INTEGRATION
from super_passkey import bp as super_passkey_bp
app.register_blueprint(super_passkey_bp)
if os.getenv("PASSKEY_ORIGIN", "").startswith("https://"):
    app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Lax")

# DAKSH STUDENT 360 INTEGRATION
from student360 import bp as student360_bp
app.register_blueprint(student360_bp, url_prefix="/student-360")

# DAKSH AUTO SUBSTITUTE INTEGRATION
from auto_substitute import bp as auto_substitute_bp
app.register_blueprint(auto_substitute_bp, url_prefix="/auto-substitute")

# DAKSH SCHOOL WING INTEGRATION
from school_wing_admin import bp as school_wing_bp
# DAKSH SCHOOL GROUP EXTENDED
import school_wing_more  # registers additional routes before blueprint registration
app.register_blueprint(school_wing_bp,url_prefix="/school-groups")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
