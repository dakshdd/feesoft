from flask import Blueprint, render_template, request, redirect, url_for, session, flash
from db import teachers_collection, users_collection
from werkzeug.security import check_password_hash
from security_runtime import check_csrf, login_attempt, login_success

teacher_login_bp = Blueprint("teacher_login_bp", __name__)


@teacher_login_bp.route("/teacher-login", methods=["GET", "POST"])
def teacher_login():

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        check_csrf()
        if not username or len(username)>128 or not password or len(password)>512:
            flash("Invalid Username or Password", "danger")
            return render_template("teacher_login.html")
        attempt=login_attempt(users_collection.database,"web-staff",username)

        import re
        from security_admin import account_active, account_version, record_login
        matches = list(users_collection.find({'username':{'$regex':'^'+re.escape(username)+'$','$options':'i'},'role':'teacher'}).limit(2))
        user = matches[0] if len(matches)==1 else None
        try:
            valid=account_active(user) and check_password_hash(user.get('password_hash',''),password)
        except (ValueError,TypeError): valid=False
        if not valid:
            flash("Invalid Username or Password", "danger")
            return render_template("teacher_login.html")
        username=user['username']

        teacher_class = str(user.get("class_id", "")).strip()
        teacher_section = str(user.get("sec_id", "")).strip()


        if not teacher_class:
            flash("Class not assigned to this teacher.", "danger")
            return render_template("teacher_login.html")

        if not teacher_section:
            flash("Section not assigned to this teacher.", "danger")
            return render_template("teacher_login.html")

        login_success(users_collection.database,attempt)
        session.clear()

        session["teacher_logged_in"] = True
        session["teacher_username"] = username
        session["user"] = username
        session["teacher_id"] = str(user.get("teacher_id") or user["_id"])
        session["account_id"] = str(user["_id"])
        session["account_version"] = account_version(user)
        session["teacher_name"] = user.get("teacher_name", username)

        session["teacher_class"] = teacher_class
        session["teacher_section"] = teacher_section

        session["school_id"] = user.get("school_id") or "SCHOOL001"
        session["role"] = "teacher"

        session.permanent = True
        session.modified = True


        record_login(user)
        flash("Login Successful!", "success")
        return redirect(url_for("teacher_login_bp.teacher_dashboard"))

    return render_template("teacher_login.html")


@teacher_login_bp.route("/teacher-dashboard")
def teacher_dashboard():

    if not session.get("teacher_logged_in"):
        return redirect(url_for("teacher_login_bp.teacher_login"))


    return render_template(
        "teacher_dashboard.html",
        teacher_name=session.get("teacher_name", "Teacher"),
        teacher_class=session.get("teacher_class", ""),
        teacher_section=session.get("teacher_section", "")
    )


@teacher_login_bp.route("/teacher-logout")
def teacher_logout():

    session.clear()

    flash("Logged Out Successfully", "success")

    return redirect(url_for("login"))