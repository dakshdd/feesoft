from flask import Blueprint, render_template, request, abort
from fee_entry import col, scope, ledger, MONTHS, YEAR, get_school
from urllib.parse import quote
from collections import defaultdict

defaulter_bp = Blueprint("defaulter_bp", __name__)


# Use the active-session fee snapshots, not a hard-coded list of fee heads.
def fee_head_catalog(query):
    heads = {}
    for student in col.find(query, {"fee_heads": 1, "_id": 0}):
        for key, config in (student.get("fee_heads") or {}).items():
            heads.setdefault(key, str(config.get("name") or key))
    heads.pop("previous_pending", None)
    return {"previous_pending": "Previous Session Dues", **dict(sorted(heads.items(), key=lambda item: item[1].casefold()))}


def outstanding_by_head(rows, periods, head):
    totals = defaultdict(int)
    for period in periods:
        for key, amount in rows.get(period, {}).items():
            if not head or key == head:
                totals[key] += amount
    return dict(totals)


@defaulter_bp.route("/report", methods=["GET", "POST"])
def defaulter_report():

    query = scope()
    school = get_school(query["school_id"]) or {}
    catalog = fee_head_catalog(query)

    if request.method == "POST":

        cls = request.form.get("class", "").strip()
        sec = request.form.get("section", "").strip()
        month = request.form.get("month", "").strip()

        head = request.form.get("fee_head", "").strip()
        if head and head not in catalog:
            abort(400, "Invalid fee head")
        if month != "all" and month not in MONTHS:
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

        all_months = month == "all"
        month_label = "All Months (Full Session)" if all_months else month
        selected_periods = MONTHS if all_months else [month]
        earlier_periods = [] if all_months else MONTHS[:MONTHS.index(month)]
        head_totals = defaultdict(int)
        report_heads = {k: v for k, v in catalog.items() if not head or k == head}

        for s in col.find(query).sort("student_name", 1):

            try:
                rows = ledger(s)

                session_heads = outstanding_by_head(rows, ["Previous Pending"], head)
                earlier_heads = outstanding_by_head(rows, earlier_periods, head)
                selected_heads = outstanding_by_head(rows, selected_periods, head)
                previous_session = sum(session_heads.values())
                previous_months = sum(earlier_heads.values())
                selected_month = sum(selected_heads.values())
                by_head = defaultdict(int)
                for bucket in (session_heads, earlier_heads, selected_heads):
                    for key, amount in bucket.items():
                        by_head[key] += amount
                        report_heads.setdefault(key, catalog.get(key, key))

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
                f"Period: {month_label}\n"
                f"Fee Head: {catalog.get(head, 'All Fee Heads')}\n\n"
                f"Previous Session Pending: "
                f"Rs. {previous_session / 100:.2f}\n"
                f"Previous Months Pending: "
                f"Rs. {previous_months / 100:.2f}\n"
                f"Selected Period Pending: "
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
                "heads": dict(by_head),
                "whatsapp_url": whatsapp_url
            })

            totals["session"] += previous_session
            totals["previous"] += previous_months
            totals["selected"] += selected_month
            totals["pending"] += pending
            for key, amount in by_head.items():
                head_totals[key] += amount

        return render_template(
            "defaulter_report.html",
            school=school,
            year=YEAR,
            class_name=cls,
            section=sec,
            month=month_label,
            selected_heading="Full Session Pending" if all_months else f"{month} Pending",
            fee_head_label=catalog.get(head, "All Fee Heads"),
            report_heads=report_heads,
            head_totals=dict(head_totals),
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
        months=MONTHS,
        fee_heads=catalog
    )
