import os
import json
from datetime import datetime, timedelta, timezone
from flask import Flask, render_template, request, redirect, url_for, session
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
app.secret_key = os.getenv("FLASK_SECRET_KEY", "dev_secret")
app.permanent_session_lifetime = timedelta(minutes=30)


# ---------------- CLERK ACCESS ----------------
@app.before_request
def restrict_clerk_access():
    if session.get("role") == "clerk":
        allowed = ["dashboard", "logout", "login", "static"]
        blueprints = (
            "master_bp", "fee_entry_bp", "receipt_bp",
            "studledg_bp", "dailyreport_bp", "defaulter_bp", "fee_reminder_bp"
        )
        endpoint = request.endpoint or ""
        if endpoint not in allowed and not endpoint.startswith(
            tuple(x + "." for x in blueprints)
        ):
            return redirect(url_for("dashboard"))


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
def get_class_section_fee_graph():
    students = list(master_collection.find({}))
    combinations = set()

    for s in students:
        cls = str(s.get("class") or s.get("class_id") or "").strip()
        sec = str(s.get("section") or s.get("sec")
                  or s.get("sec_id") or "").strip()
        if cls:
            combinations.add((cls, sec))

    classes = sorted({x[0] for x in combinations})
    selected_class = request.args.get("fee_class", "").strip()
    if selected_class not in classes:
        selected_class = classes[0] if classes else ""

    sections = sorted(
        {sec for cls, sec in combinations if cls == selected_class})
    selected_section = request.args.get("fee_section", "").strip()
    if selected_section not in sections:
        selected_section = sections[0] if sections else ""

    graph = []
    for month in FEE_MONTHS:
        total = paid = 0.0

        for s in students:
            cls = str(s.get("class") or s.get("class_id") or "").strip()
            sec = str(s.get("section") or s.get("sec")
                      or s.get("sec_id") or "").strip()

            if cls != selected_class or sec != selected_section:
                continue

            # Monthly payable amount from fee_entry.py calculation
            due_data = month_detail(s, month) or {}
            total += float(due_data.get("total", 0) or 0)

            # Paid amount excludes cancelled receipts; handles old transactions too
            adm = str(s.get("adm_code", "")).strip()
            paid_map = month_paid_map(adm, s) if adm else {}
            paid += float(paid_map.get(month, 0) or 0)

        total = round(total, 2)
        paid = round(paid, 2)
        graph.append({
            "month": month[:3],
            "total": total,
            "paid": paid,
            "pending": round(max(total - paid, 0), 2)
        })

    return classes, sections, selected_class, selected_section, graph


# ---------------- LOGIN ----------------
@app.route("/", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        user = users_collection.find_one({
            "username": {"$regex": f"^{username}$", "$options": "i"}
        })

        valid = False
        if user:
            try:
                valid = check_password_hash(
                    user.get("password_hash", ""), password)
            except Exception:
                valid = False

        if valid:
            session.clear()
            session.permanent = True
            role = user.get("role", "user")

            if role == "teacher":
                session.update({
                    "user": user.get("username", username),
                    "role": "teacher",
                    "teacher_logged_in": True,
                    "teacher_id": str(user.get("_id")),
                    "teacher_name": user.get("teacher_name", user.get("username", username)),
                    "teacher_class": user.get("class_id", ""),
                    "teacher_section": user.get("sec_id", ""),
                    "school_id": user.get("school_id", "SCHOOL001")
                })
                return redirect(url_for("teacher_login_bp.teacher_dashboard"))

            if role in ["admin", "clerk"]:
                session["user"] = user.get("username", username)
                session["role"] = role
                session["school_id"] = user.get("school_id") or "SCHOOL001"
                return redirect(url_for("dashboard"))

        return render_template("login.html", error="Invalid username or password.")
    return render_template("login.html")


# ---------------- DASHBOARD ----------------
@app.route("/dashboard")
def dashboard():
    if "user" not in session or session.get("role") not in ["admin", "clerk"]:
        return redirect(url_for("login"))
    return render_template("base.html", role=session.get("role"), school=get_school())


# ---------------- TODAY ATTENDANCE (read only) ----------------
def dashboard_attendance(today):
    school = session.get("school_id") or "SCHOOL001"
    ids = [school, "SCH001"] if school == "SCHOOL001" else [school]
    day = today.isoformat()
    def summarize(roster, records, field):
        aliases = {"P":"P", "PRESENT":"P", "A":"A", "ABSENT":"A", "L":"L", "LEAVE":"L", "HD":"HD", "HALF DAY":"HD", "H":"H", "HOLIDAY":"H"}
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
    students = {str(r.get("adm_code", "")).strip() for r in master_collection.find({"$or":[{"school_id":{"$in":ids}},{"school_id":{"$exists":False}}]}, {"adm_code":1})} - {"", "None"}
    staff = {str(r["_id"]) for r in teachers_collection.find({"school_id":{"$in":ids},"status":{"$ne":"Inactive"}}, {"joining_date":1}) if not r.get("joining_date") or str(r["joining_date"])[:10] <= day}
    student_records = master_collection.database["attendance"].find({"school_id":school,"date":day})
    staff_records = teachers_collection.database["staff_attendance"].find({"school_id":school,"date":day})
    return summarize(students, student_records, "adm_code"), summarize(staff, staff_records, "staff_id")

# ---------------- WELCOME ----------------
@app.route("/welcome")
def home():
    if "user" not in session:
        return redirect(url_for("login"))

    total_students = master_collection.count_documents({})
    male_count = master_collection.count_documents({
        "gender": {"$regex": "^male$", "$options": "i"}
    })
    female_count = master_collection.count_documents({
        "gender": {"$regex": "^female$", "$options": "i"}
    })
    new_admissions = master_collection.count_documents({
        "doa": {"$regex": r"^\d{2}-\d{2}-2026$"}
    })

    male_percent = round(male_count * 100 / total_students,
                         1) if total_students else 0
    female_percent = round(female_count * 100 /
                           total_students, 1) if total_students else 0
    new_admissions_percent = round(
        new_admissions * 100 / total_students, 1) if total_students else 0
    total_employees = teachers_collection.count_documents({})

    # Today's Cash + Online Collection (IST)
    ist = timezone(timedelta(hours=5, minutes=30))
    today = datetime.now(ist).date()
    start = datetime.combine(today, datetime.min.time())
    end = start + timedelta(days=1)
    ddmmyyyy, iso = today.strftime("%d-%m-%Y"), today.strftime("%Y-%m-%d")

    transactions = tran_collection.find({
        "$or": [
            {"date": {"$gte": start, "$lt": end}},
            {"date": {"$regex": "^" + ddmmyyyy + "$"}},
            {"date": {"$regex": "^" + iso}}
        ],
        "is_cancelled": {"$ne": True},
        "status": {"$nin": ["Cancelled", "Canceled", "Void", "Reversed"]}
    })

    cash = online = 0.0
    for t in transactions:
        amount = t.get("paid_amount")
        if amount in (None, ""):
            amount = t.get("paid")
        if amount in (None, ""):
            amount = t.get("amount", 0)
        try:
            amount = float(str(amount).replace(
                ",", "").replace("₹", "").strip() or 0)
        except (TypeError, ValueError):
            continue

        if str(t.get("payment_mode", "Cash")).strip().lower() == "cash":
            cash += amount
        else:
            online += amount

    classes, sections, selected_class, selected_section, fee_graph = get_class_section_fee_graph()

    student_today, staff_today = dashboard_attendance(today) if session.get("role") == "admin" else (None, None)

    return render_template(
        "welcome.html",
        student_today=student_today,
        staff_today=staff_today,
        total_students=total_students,
        male_count=male_count,
        female_count=female_count,
        new_admissions=new_admissions,
        male_percent=male_percent,
        female_percent=female_percent,
        new_admissions_percent=new_admissions_percent,
        total_employees=total_employees,
        today_cash_collection=round(cash, 2),
        today_online_collection=round(online, 2),
        today_fee_collection=round(cash + online, 2),
        fee_classes=classes,
        fee_sections=sections,
        selected_fee_class=selected_class,
        selected_fee_section=selected_section,
        fee_graph=fee_graph,
        school=get_school()
    )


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
            "username": {"$regex": f"^{username}$", "$options": "i"}
        }):
            return page_error("User already exists!")

        doc = {
            "username": username,
            "password_hash": generate_password_hash(password),
            "role": role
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
    if "user" not in session or session.get("role") not in ["admin", "teacher"]:
        return redirect(url_for("login"))

    if request.method == "POST":
        adm = request.form.get("adm_code", "").strip()
        password = request.form.get("new_password", "")
        if not adm or not password:
            return render_template("reset_password.html",
                                   error="Admission code and new password required!")

        student = master_collection.find_one({"adm_code": adm})
        if not student:
            return render_template("reset_password.html",
                                   error="Admission code not found!")

        master_collection.update_one(
            {"adm_code": adm},
            {"$set": {"password_hash": generate_password_hash(password)}}
        )
        return render_template(
            "reset_password.html",
            success=f"Password reset for Admission {adm}"
        )

    return render_template("reset_password.html")


# ---------------- BLUEPRINTS ----------------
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

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
