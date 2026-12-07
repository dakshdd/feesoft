from flask import Blueprint, render_template, request, abort
from fee_entry import col, scope, ledger, MONTHS, YEAR, get_school
from urllib.parse import quote

defaulter_bp = Blueprint("defaulter_bp", __name__)


@defaulter_bp.route("/report", methods=["GET", "POST"])
def defaulter_report():

    query = scope()
    school = get_school(query["school_id"]) or {}

    if request.method == "POST":

        cls = request.form.get("class", "").strip()
        sec = request.form.get("section", "").strip()
        month = request.form.get("month", "").strip()

        if month not in MONTHS:
            abort(400, "Invalid month")

        if cls:
            query["class"] = cls

        if sec:
            query["$or"] = [
                {"sec": sec},
                {"section": sec}
            ]

        defaulters = []
        errors = []

        totals = {
            "session": 0,
            "previous": 0,
            "selected": 0,
            "pending": 0
        }

        index = MONTHS.index(month)

        for s in col.find(query).sort("student_name", 1):

            try:
                rows = ledger(s)

                previous_session = sum(
                    rows.get("Previous Pending", {}).values()
                )

                previous_months = sum(
                    sum(rows.get(m, {}).values())
                    for m in MONTHS[:index]
                )

                selected_month = sum(
                    rows.get(month, {}).values()
                )

            except (ValueError, ArithmeticError, KeyError) as e:
                errors.append(
                    str(s.get("adm_code", "")) + ": " + str(e)
                )
                continue

            pending = (
                previous_session
                + previous_months
                + selected_month
            )

            if pending <= 0:
                continue

            mobile = str(
                s.get("whatsapp")
                or s.get("whatsapp_no")
                or s.get("parent_whatsapp")
                or s.get("parent_phone")
                or s.get("contact")
                or s.get("mobile")
                or s.get("phone")
                or ""
            )

            phone = "".join(
                c for c in mobile if c.isdigit()
            )

            if len(phone) == 10:
                phone = "91" + phone

            school_name = (
                school.get("school_name")
                or school.get("name")
                or "School"
            )

            message = (
                f"Dear Parent,\n"
                f"Fee reminder for {s.get('student_name', '')}\n"
                f"Admission No: {s.get('adm_code', '')}\n"
                f"Session: {YEAR}\n"
                f"Month: {month}\n\n"
                f"Previous Session Pending: "
                f"Rs. {previous_session / 100:.2f}\n"
                f"Previous Months Pending: "
                f"Rs. {previous_months / 100:.2f}\n"
                f"Selected Month Pending: "
                f"Rs. {selected_month / 100:.2f}\n"
                f"Total Pending: Rs. {pending / 100:.2f}\n\n"
                f"Kindly deposit the outstanding fee.\n"
                f"Regards,\n{school_name}"
            )

            whatsapp_url = ""

            if 11 <= len(phone) <= 15:
                whatsapp_url = (
                    f"https://wa.me/{phone}"
                    f"?text={quote(message, safe='')}"
                )

            defaulters.append({
                "adm_code": s.get("adm_code", ""),
                "student_name": s.get("student_name", ""),
                "father_name": s.get("father_name", ""),
                "class": s.get("class", ""),
                "section": s.get("sec") or s.get("section", ""),
                "mobile": mobile,
                "session": previous_session,
                "previous": previous_months,
                "selected": selected_month,
                "pending": pending,
                "whatsapp_url": whatsapp_url
            })

            totals["session"] += previous_session
            totals["previous"] += previous_months
            totals["selected"] += selected_month
            totals["pending"] += pending

        return render_template(
            "defaulter_report.html",
            school=school,
            year=YEAR,
            class_name=cls,
            section=sec,
            month=month,
            defaulters=defaulters,
            total_defaulters=len(defaulters),
            totals=totals,
            errors=errors
        )

    classes = sorted(
        str(c) for c in col.distinct("class", query) if c
    )

    sections = sorted({
        str(s) for s in (
            col.distinct("sec", query)
            + col.distinct("section", query)
        ) if s
    })

    return render_template(
        "defaulter_form.html",
        school=school,
        year=YEAR,
        classes=classes,
        sections=sections,
        months=MONTHS
    )
