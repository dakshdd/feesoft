
from flask import Blueprint, request, render_template, render_template_string
from bson.objectid import ObjectId
from markupsafe import escape
from db import master_collection, tran_collection, get_school

receipt_bp = Blueprint("receipt_bp", __name__)

base_layout = """
<!DOCTYPE html>
<html>
<head>
<title>Re-Print Receipts</title>
<style>
body{font-family:Segoe UI,sans-serif;margin:0;background:#f4f6f9}
.container{max-width:900px;margin:40px auto;background:#fff;padding:30px;
border-radius:10px;box-shadow:0 4px 10px #0002}
h2{color:#2c3e50;margin-bottom:20px}
form{margin-bottom:20px}
input[type=text]{padding:10px;width:250px;border:1px solid #ccc;border-radius:5px}
button{padding:10px 20px;background:#1abc9c;color:#fff;border:0;border-radius:5px;cursor:pointer}
table{border-collapse:collapse;width:100%;margin-top:20px}
th,td{border:1px solid #ddd;padding:10px;text-align:center}
th{background:#2c3e50;color:#fff}
tr:nth-child(even){background:#f9f9f9}
a.print-btn{background:#3498db;color:#fff;padding:6px 12px;border-radius:5px;text-decoration:none}
.cancel{background:#ffd6d6!important;color:#900;font-weight:bold}
.active{color:green;font-weight:bold}
.badge{background:#c0392b;color:white;padding:5px 10px;border-radius:4px}
</style>
</head>
<body><div class="container">{{content|safe}}</div></body>
</html>
"""

MONTHS_ORDER = [
    "April", "May", "June", "July", "August", "September",
    "October", "November", "December", "January", "February", "March"
]

MONTH_MAP = {m.lower(): m for m in MONTHS_ORDER}
MONTH_MAP["sept"] = "September"


def is_cancelled(r):
    statuses = ("CANCEL", "CANCELLED", "CANCELED", "VOID", "VOIDED")

    for key in ("status", "transaction_status", "receipt_status",
                "payment_status", "cancel_status"):
        if str(r.get(key, "")).strip().upper() in statuses:
            return True

    for key in ("is_cancelled", "cancelled", "is_cancel",
                "is_void", "voided"):
        v = r.get(key)
        if v is True or str(v).strip().lower() in ("true", "yes", "1"):
            return True

    return False


def cancelled_page(r):
    return render_template_string(base_layout, content=f"""
        <h2>Receipt Details</h2>
        <p><b>Receipt No:</b> {escape(str(r.get('receipt_no', '')))}</p>
        <p><b>Admission No:</b> {escape(str(r.get('adm_code', '')))}</p>
        <p><b>Student:</b> {escape(str(r.get('student_name', '')))}</p>
        <p><b>Status:</b> <span class="badge">CANCELLED</span></p>
        <h3 style="color:#c0392b">This receipt has been cancelled.
        Reprinting is not allowed.</h3>
        <button onclick="history.back()">Go Back</button>
    """)


def get_months(data):
    found = []

    def add_month(value):
        if isinstance(value, str):
            for item in value.replace(";", ",").split(","):
                month = MONTH_MAP.get(item.strip().lower())
                if month and month not in found:
                    found.append(month)

        elif isinstance(value, (list, tuple, set)):
            for item in value:
                add_month(item)

        elif isinstance(value, dict):
            for key in value:
                add_month(str(key))

    for key in [
        "month_details", "months", "selected_months",
        "paid_months", "fee_months", "month_list",
        "months_paid", "selected_month", "month"
    ]:
        if data.get(key):
            add_month(data[key])

    return [m for m in MONTHS_ORDER if m in found]


def prepare_receipt(receipt):
    student = master_collection.find_one({
        "adm_code": receipt.get("adm_code", "")
    }) or {}

    data = dict(receipt)
    school = get_school() or {}

    months = get_months(data)
    month_text = ", ".join(months) if months else "N/A"

    data["months"] = months
    data["selected_month"] = month_text
    data["selected_months"] = months
    data["month"] = month_text

    data.update({
        "school_name": school.get("school_name", ""),
        "school_address": school.get("address", ""),
        "school_phone": school.get("phone", ""),
        "student_name": student.get(
            "student_name", data.get("student_name", "")
        ),
        "student_class": student.get(
            "class", data.get("class", "")
        ),
        "father_name": student.get(
            "father_name", data.get("father_name", "")
        ),
        "section": student.get(
            "sec", student.get("section", data.get("section", ""))
        ),
        "payment_mode": data.get(
            "payment_mode", data.get("mode", "Cash")
        )
    })

    for key in [
        "admission_fee", "annual_fee", "tuition_fee",
        "transport_fee", "devl_fee", "eclass",
        "science", "computer", "kgarten"
    ]:
        try:
            data[key] = float(data.get(key, 0) or 0)
        except:
            data[key] = 0

    paid_amount = float(
        data.get("paid_amount", data.get("paid", 0)) or 0
    )
    amount_paid = float(data.get("amount_paid", 0) or 0)
    balance_amount = float(
        data.get("balance_amount", data.get("balance", 0)) or 0
    )
    late_fee = float(
        data.get("late_fee", data.get("auto_late_fee", 0)) or 0
    )

    if not amount_paid:
        details = data.get("month_details") or {}
        if details:
            amount_paid = round(sum(
                float(x.get("total", 0) or 0)
                for x in details.values() if isinstance(x, dict)
            ), 2)

    if not balance_amount and amount_paid:
        balance_amount = max(round(amount_paid - paid_amount, 2), 0)

    data["amount_paid"] = amount_paid
    data["paid_amount"] = amount_paid
    data["paid"] = amount_paid
    data["balance_amount"] = balance_amount
    data["balance"] = balance_amount
    data["late_fee"] = late_fee
    data["auto_late_fee"] = late_fee
    data["total_received"] = round(amount_paid + late_fee, 2)

    return data


@receipt_bp.route("/home", methods=["GET", "POST"])
def receipt_home():
    if request.method == "POST":
        receipt_no = request.form.get("receipt_no", "").strip()

        receipt = tran_collection.find_one({
            "receipt_no": receipt_no
        })

        if not receipt:
            return render_template_string(
                base_layout,
                content=f"<h2>No receipt found: {escape(receipt_no)}</h2>"
            )

        if is_cancelled(receipt):
            return cancelled_page(receipt)

        return render_template("receipt.html", **prepare_receipt(receipt))

    form_html = """
    <h2>🔎 Re-Print by Receipt No</h2>
    <form method="POST">
        <label>Receipt Number:</label>
        <input type="text" name="receipt_no"
               placeholder="e.g. REC-00001" required>
        <button type="submit">Search & Print</button>
    </form>
    """
    return render_template_string(base_layout, content=form_html)


@receipt_bp.route("/", methods=["GET", "POST"])
def receipts_home():
    if request.method == "POST":
        adm_code = request.form.get("admission_no", "").strip()

        receipts = list(
            tran_collection.find({"adm_code": adm_code}).sort("date", -1)
        )

        if not receipts:
            return render_template_string(
                base_layout,
                content=f"<h2>No receipts found for {escape(adm_code)}</h2>"
            )

        table_html = f"""
        <h2>Receipts for Admission No: {escape(adm_code)}</h2>
        <table>
        <tr>
            <th>Receipt No</th><th>Month</th><th>Date</th>
            <th>Paid</th><th>Balance</th><th>Status</th><th>Action</th>
        </tr>
        """

        for r in receipts:
            cancelled = is_cancelled(r)
            months = get_months(r)
            month_text = ", ".join(months) if months else "N/A"

            late = float(r.get("late_fee", r.get("auto_late_fee", 0)) or 0)
            paid = float(r.get("paid_amount", r.get("paid", 0)) or 0) + late
            balance = float(
                r.get("balance_amount", r.get("balance", 0)) or 0
            )

            status = (
                '<span class="badge">CANCELLED</span>'
                if cancelled else
                '<span class="active">ACTIVE</span>'
            )

            action = (
                '<b style="color:#c0392b">Not Printable</b>'
                if cancelled else
                f'<a class="print-btn" href="/receipts/print/{r["_id"]}" target="_blank">🖨️ Print</a>'
            )

            table_html += f"""
            <tr class="{'cancel' if cancelled else ''}">
                <td>{escape(str(r.get('receipt_no', '')))}</td>
                <td>{escape(month_text)}</td>
                <td>{escape(str(r.get('date', '')))}</td>
                <td>₹{paid:.2f}</td>
                <td>₹{balance:.2f}</td>
                <td>{status}</td>
                <td>{action}</td>
            </tr>
            """

        table_html += "</table>"

        return render_template_string(base_layout, content=table_html)

    form_html = """
    <h2>🔎 Re-Print by Admission No</h2>
    <form method="POST">
        <label>Admission Number:</label>
        <input type="text" name="admission_no"
               placeholder="e.g. ADM-0019" required>
        <button type="submit">Search</button>
    </form>
    """

    return render_template_string(base_layout, content=form_html)


@receipt_bp.route("/print/<receipt_id>")
def print_receipt(receipt_id):
    try:
        receipt = tran_collection.find_one({
            "_id": ObjectId(receipt_id)
        })
    except Exception:
        return "<h2>Invalid receipt ID format</h2>"

    if not receipt:
        return "<h2>Receipt not found</h2>"

    # Direct URL also cannot print cancelled receipts
    if is_cancelled(receipt):
        return cancelled_page(receipt)

    return render_template(
        "receipt.html",
        **prepare_receipt(receipt)
    )
