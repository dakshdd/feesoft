from transport_schedule import transport_due
from flask import Blueprint, render_template, render_template_string, request, redirect, url_for, session, flash, jsonify
import os
import re
import html
import requests
from db import master_collection, counters_collection, tran_collection, master_col, get_school
from pymongo import ReturnDocument
from student_photo_store import photo_response

students_photos = master_col.database["students_photos"]
from datetime import timezone, timedelta
import datetime

IST = timezone(timedelta(hours=5, minutes=30))
fee_entry_bp = Blueprint("fee_entry_bp", __name__)
MONTHS = ["April", "May", "June", "July", "August", "September",
          "October", "November", "December", "January", "February", "March"]
HEADS = ["admission_fee", "annual_fee", "tuition_fee", "transport_fee",
         "devl_fee", "eclass", "science", "computer", "kgarten"]
WA_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
WA_PHONE_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
WA_API_VERSION = os.getenv("WHATSAPP_API_VERSION", "v23.0")
WA_TEMPLATE = os.getenv("WHATSAPP_FEE_TEMPLATE", "fee_payment_confirmation")
WA_LANGUAGE = os.getenv("WHATSAPP_TEMPLATE_LANGUAGE", "en_US")


def money(v):
    try:
        n = float(v or 0)
        return round(n, 2) if n == n and abs(n) != float("inf") else 0.0
    except (TypeError, ValueError):
        return 0.0


def transaction_is_cancelled(t):
    return bool(t.get("is_cancelled")) or str(t.get("status", "")).strip().lower() in ("cancelled", "canceled", "void", "reversed")


def active_transactions(adm):
    return list(tran_collection.find({"adm_code": adm}))


def month_detail(s, m):
    tr = transport_due(s, m)
    d = {"admission_fee": money(s.get("admission_fee")) if m == "April" else 0,
         "annual_fee": money(s.get("annual_fee")) if m == "April" else 0,
         "tuition_fee": money(s.get("tuition_fee")), "transport_fee": round(tr, 2),
         "devl_fee": round(money(s.get("devl_fee"))/12, 2), "eclass": round(money(s.get("eclass"))/12, 2),
         "science": round(money(s.get("science"))/12, 2), "computer": round(money(s.get("computer"))/12, 2),
         "kgarten": round(money(s.get("kgarten"))/12, 2)}
    d["total"] = round(sum(d.values()), 2)
    return d


def month_paid_map(adm, student=None):
    """Calculate monthly paid values; legacy multi-month receipts are allocated once in April-March order."""
    s = student or master_col.find_one({"adm_code": adm}) or {}
    out = {m: 0.0 for m in MONTHS}
    txs = tran_collection.find({"adm_code": adm}).sort([
        ("date", 1), ("_id", 1)])
    for t in txs:
        if transaction_is_cancelled(t):
            continue
        md = t.get("month_details") or {}
        if md:
            for m in MONTHS:
                if m in md:
                    out[m] = round(out[m]+money(md[m].get("paid", 0)), 2)
            continue
        txmonths = t.get("months") or (
            [t.get("month")] if t.get("month") else [])
        txmonths = [m for m in MONTHS if m in txmonths]
        remaining = money(
            t.get("paid_amount", t.get("paid", t.get("amount_paid", 0))))
        for m in txmonths:
            due = month_detail(s, m)["total"]
            outstanding = max(due-out[m], 0)
            part = min(remaining, outstanding)
            out[m] = round(out[m]+part, 2)
            remaining = round(remaining-part, 2)
            if remaining <= 0:
                break
    return {m: round(v, 2) for m, v in out.items()}


def month_paid(adm, m, paid_map=None):
    return (paid_map if paid_map is not None else month_paid_map(adm)).get(m, 0.0)


def month_head_paid(adm, m, student=None, paid_map=None):
    s = student or master_col.find_one({"adm_code": adm}) or {}
    paid = min(month_paid(adm, m, paid_map), month_detail(s, m)["total"])
    out = {h: 0.0 for h in HEADS}
    for h in HEADS:
        part = min(paid, money(month_detail(s, m).get(h, 0)))
        out[h] = round(part, 2)
        paid = round(paid-part, 2)
        if paid <= 0:
            break
    return out


def recalculate_student(adm):
    s = master_col.find_one({"adm_code": adm})
    if not s:
        return None
    txs = [t for t in tran_collection.find(
        {"adm_code": adm}) if not transaction_is_cancelled(t)]
    paid_total = round(
        sum(money(t.get("paid_amount", t.get("paid", 0))) for t in txs), 2)
    month_paid_values = month_paid_map(adm, s)
    total_fee = money(s.get("total_fee"))
    if total_fee <= 0:
        total_fee = round(sum(month_detail(s, m)["total"] for m in MONTHS), 2)
    balance = round(max(total_fee-paid_total, 0), 2)
    head_paid = {h: 0.0 for h in HEADS}
    for m in MONTHS:
        for h, v in month_head_paid(adm, m, s, month_paid_values).items():
            head_paid[h] = round(head_paid[h]+v, 2)
    sets = {"paid_fee": paid_total, "balance_fee": balance}
    for m in MONTHS:
        due = month_detail(s, m)["total"]
        p = min(month_paid_values[m], due)
        sets[f"{m.lower()}_status"] = "Paid" if due > 0 and p >= due else "Partial" if p > 0 else "Unpaid"
    for h in HEADS:
        sets[f"{h}_paid"] = head_paid[h]
    master_col.update_one({"adm_code": adm}, {"$set": sets})
    return {"paid_fee": paid_total, "balance_fee": balance, "month_paid": month_paid_values}


def paid_months(adm, s=None, paid_map=None):
    s = s or master_col.find_one({"adm_code": adm})
    if not s:
        return set()
    p = paid_map if paid_map is not None else month_paid_map(adm, s)
    return {m for m in MONTHS if month_detail(s, m)["total"] > 0 and p[m] >= month_detail(s, m)["total"]}


def next_unpaid_month(adm):
    s = master_col.find_one({"adm_code": adm})
    if not s:
        return None
    p = month_paid_map(adm, s)
    return next((m for m in MONTHS if p[m] < month_detail(s, m)["total"]), None)


def next_receipt():
    c = counters_collection.find_one_and_update({"_id": "receipt_number"}, {
                                                "$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
    return f"REC-{c['seq']:05d}"


def late_fine(m, dt=None):
    if not dt:
        return 0
    i = MONTHS.index(m)
    mn = i+4
    if mn > 12:
        mn -= 12
    y = dt.year
    if mn >= 4 and dt.month < 4:
        y -= 1
    due = datetime.date(y, mn, 10)
    pay = dt.date() if hasattr(dt, "date") else dt
    return round(max((pay-due).days, 0)*5, 2)


def _wa_number(v):
    n = "".join(c for c in str(v or "") if c.isdigit())
    if len(n) == 10:
        n = "91"+n
    return n if len(n) >= 10 else ""


def send_fee_whatsapp(student, t):
    if not WA_TOKEN or not WA_PHONE_ID:
        return False, "WhatsApp credentials not configured"
    phone = _wa_number(student.get("whatsapp") or student.get("whatsapp_no") or student.get("parent_whatsapp") or student.get(
        "parent_phone") or student.get("contact") or student.get("mobile") or student.get("phone"))
    if not phone:
        return False, "Parent WhatsApp number not found"
    params = [student.get("student_name", "Student"), student.get("adm_code", t.get("adm_code", "")), ", ".join(t.get("months", [])) or "-",
              f"₹{money(t.get('amount_paid')):.2f}", f"₹{money(t.get('paid_amount')):.2f}", f"₹{money(t.get('balance_amount')):.2f}", str(t.get("receipt_no", ""))]
    payload = {"messaging_product": "whatsapp", "to": phone, "type": "template", "template": {"name": WA_TEMPLATE, "language": {
        "code": WA_LANGUAGE}, "components": [{"type": "body", "parameters": [{"type": "text", "text": str(x)} for x in params]}]}}
    try:
        r = requests.post(f"https://graph.facebook.com/{WA_API_VERSION}/{WA_PHONE_ID}/messages", headers={
                          "Authorization": f"Bearer {WA_TOKEN}", "Content-Type": "application/json"}, json=payload, timeout=10)
        data = r.json() if r.content else {}
        if r.ok and data.get("messages"):
            return True, data["messages"][0].get("id", "")
        return False, data.get("error", {}).get("message", r.text[:300])
    except Exception as e:
        return False, str(e)


def save_payment(adm, months, amount, mode, remark, late_fee_value=None):
    s = master_col.find_one({"adm_code": adm})
    if not s:
        return None, "Student not found"
    months = [m for m in MONTHS if m in set(months or [])]
    if not months:
        return None, "Please select at least one month"
    summary = recalculate_student(adm) or {}
    s = master_col.find_one({"adm_code": adm}) or s
    pmap = month_paid_map(adm, s)
    details = {}
    head_totals = {h: 0.0 for h in HEADS}
    for m in months:
        original = month_detail(s, m)
        already = pmap[m]
        outstanding = round(max(original["total"]-already, 0), 2)
        if outstanding <= 0:
            continue
        hp = month_head_paid(adm, m, s, pmap)
        heads = {}
        for h in HEADS:
            bal = round(max(money(original[h])-money(hp[h]), 0), 2)
            if bal > 0:
                heads[h] = {"total": money(original[h]), "paid_before": money(
                    hp[h]), "paid": 0.0, "balance": bal}
                head_totals[h] = round(head_totals[h]+bal, 2)
        details[m] = {"original_total": original["total"], "already_paid": already,
                      "heads": heads, "total": outstanding, "paid": 0.0, "balance": outstanding}
    if not details:
        return None, "Selected months are already fully paid"
    due = round(sum(d["balance"] for d in details.values()), 2)
    paid = money(amount)
    if paid <= 0:
        return None, "Please enter Paid Amount"
    if paid > due:
        return None, "Paid Amount cannot be greater than Amount Due"
    if paid > money(summary.get("balance_fee", s.get("balance_fee", s.get("total_fee", 0)))):
        return None, "Paid Amount cannot be greater than student balance"
    dt = datetime.datetime.now(IST).replace(tzinfo=None)
    remaining = paid
    paid_heads = {h: 0.0 for h in HEADS}
    for m, d in details.items():
        if remaining <= 0:
            break
        mp = min(remaining, d["balance"])
        d["paid"] = round(mp, 2)
        d["balance"] = round(d["balance"]-mp, 2)
        r = mp
        for h, hd in d["heads"].items():
            hp = min(r, hd["balance"])
            hd["paid"] = round(hp, 2)
            paid_heads[h] = round(paid_heads[h]+hp, 2)
            r = round(r-hp, 2)
            if r <= 0:
                break
        remaining = round(remaining-mp, 2)
    auto_fine = round(sum(late_fine(m, dt) for m in details), 2)
    fine = max(money(late_fee_value),
               0) if late_fee_value is not None else auto_fine
    late_details = {m: late_fine(m, dt) for m in details}
    t = {"receipt_no": next_receipt(), "adm_code": adm, "student_name": s.get("student_name", ""), "class": s.get("class", ""), "section": s.get("section", s.get("sec", "")), "collected_by": session.get("user", "Unknown"), "collected_by_role": session.get("role", "Unknown"), "father_name": s.get("father_name", ""), "months": list(details), "month_details": details, "head_totals": head_totals, "paid_head_totals": paid_heads, "amount_paid": due, "paid_amount": paid, "paid": paid, "balance_amount": round(max(due-paid, 0), 2),
         "balance": round(max(due-paid, 0), 2), "student_balance": round(max(money(summary.get("balance_fee", 0))-paid, 0), 2), "month_total": due, "is_balance_payment": any(d["already_paid"] > 0 for d in details.values()), "payment_type": "Balance Payment" if any(d["already_paid"] > 0 for d in details.values()) else "New Payment", "late_fee": fine, "auto_late_fee": auto_fine, "late_fee_details": late_details, "date": dt, "payment_mode": mode or "Cash", "remark": remark or "", "month": list(details)[0] if len(details) == 1 else None}
    try:
        result = tran_collection.insert_one(t)
        summary = recalculate_student(adm)
        t["student_balance"] = summary["balance_fee"]
        tran_collection.update_one({"_id": result.inserted_id}, {
                                   "$set": {"student_balance": summary["balance_fee"]}})
    except Exception as e:
        return None, f"Payment save failed: {e}"
    return t, None


def build_receipt_data(t):
    months = t.get("months") or ([t["month"]] if t.get("month") else [])
    ht = t.get("head_totals") or {}
    total = round(sum(money(ht.get(h, 0)) for h in HEADS), 2)
    if total <= 0:
        total = money(t.get("amount_paid", t.get("month_total", 0)))
    paid = money(t.get("paid_amount", t.get("paid", 0)))
    bal = money(t.get("balance_amount", t.get("balance", 0)))
    bp = t.get("is_balance_payment", False)
    return {"receipt_no": t.get("receipt_no", ""), "adm_code": t.get("adm_code", ""), "student_name": t.get("student_name", ""), "student_class": t.get("class", ""), "section": t.get("section", t.get("sec", "")), "father_name": t.get("father_name", ""), "months": months, "head_totals": ht, "month_total": total, "total_fee": total, "amount_paid": paid, "paid_amount": paid, "balance_amount": bal, "student_balance": money(t.get("student_balance", 0)), "is_balance_payment": bp, "payment_type": t.get("payment_type", "New Payment"), "late_fee": money(t.get("late_fee", 0)), "auto_late_fee": money(t.get("auto_late_fee", 0)), "late_fee_details": t.get("late_fee_details", {}), "payment_mode": t.get("payment_mode", "Cash"), "remark": t.get("remark", ""), "date": t.get("date", "")}


def admin_only(): return bool(session.get("user")) and str(
    session.get("role", "")).lower() == "admin"


@fee_entry_bp.route("/transactions", methods=["GET", "POST"])
def transaction_cancel_home():
    if not admin_only():
        return "<h3>Access denied. Admin only.</h3>", 403
    message = ""
    adm = request.args.get("adm_code", "").strip(
    ) or request.form.get("search_adm", "").strip()
    if request.method == "POST":
        tran_id = request.form.get("tran_id", "").strip()
        reason = request.form.get("reason", "").strip()
        try:
            from bson.objectid import ObjectId
            oid = ObjectId(tran_id)
        except Exception:
            return "<h3>Invalid transaction ID</h3>", 400
        record = tran_collection.find_one({"_id": oid})
        if not record:
            message = "Transaction not found."
        elif transaction_is_cancelled(record):
            message = "This transaction is already cancelled."
        else:
            res = tran_collection.update_one({"_id": oid, "is_cancelled": {"$ne": True}, "status": {"$nin": ["Cancelled", "Canceled", "Void", "Reversed"]}}, {"$set": {
                                             "is_cancelled": True, "status": "Cancelled", "cancelled_at": datetime.datetime.now(IST).replace(tzinfo=None), "cancelled_by": session.get("user", "Admin"), "cancellation_reason": reason or "Cancelled by admin"}})
            if res.modified_count:
                summary = recalculate_student(record.get("adm_code", "")) or {
                    "paid_fee": 0, "balance_fee": 0}
                message = f"Receipt {record.get('receipt_no', '')} cancelled. Paid: ₹{summary['paid_fee']:.2f} | Balance: ₹{summary['balance_fee']:.2f}"
            else:
                message = "Transaction could not be cancelled; refresh and try again."
    records = list(tran_collection.find(
        {"adm_code": adm} if adm else {}).sort("date", -1).limit(100))
    rows = []
    for t in records:
        cancelled = transaction_is_cancelled(t)
        dt = t.get("date", "")
        if hasattr(dt, "strftime"):
            dt = dt.strftime("%d-%m-%Y %I:%M %p")
        action = "<b style='color:#b02a37'>Cancelled</b>" if cancelled else f"""<form method="post" onsubmit="return confirm('Cancel this transaction? Student paid and balance will be recalculated.');"><input type="hidden" name="tran_id" value="{html.escape(str(t['_id']))}"><input type="hidden" name="search_adm" value="{html.escape(adm)}"><input name="reason" placeholder="Reason (optional)" style="width:145px;padding:5px"><button style="background:#dc3545;color:white">Cancel</button></form>"""
        vals = [t.get("receipt_no", ""), t.get("adm_code", ""), t.get("student_name", ""), ", ".join(t.get("months", []) or [
        ]), dt, f"₹{money(t.get('paid_amount', t.get('paid', 0))):.2f}", "CANCELLED" if cancelled else "Active"]
        rows.append(
            "<tr>"+"".join(f"<td>{html.escape(str(v))}</td>" for v in vals)+f"<td>{action}</td></tr>")
    table = "".join(
        rows) or '<tr><td colspan="8">No transactions found</td></tr>'
    page = f"""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>Transaction Cancellation</title><style>body{{font-family:Arial;background:#f4f6fb;padding:20px}}.wrap{{background:white;padding:20px;border-radius:10px;overflow:auto}}input,button{{padding:8px;border:1px solid #ccc;border-radius:5px}}button{{cursor:pointer}}table{{border-collapse:collapse;width:100%;margin-top:18px;font-size:13px}}th,td{{padding:9px;border:1px solid #ddd;text-align:center;white-space:nowrap}}th{{background:#243b55;color:white}}.msg{{background:#e8f5e9;padding:10px;margin:12px 0;border-radius:5px}}</style></head><body><div class="wrap"><h2>Transaction Cancellation (Admin)</h2><form method="get"><input name="adm_code" value="{html.escape(adm)}" placeholder="Search Admission Code"><button>Search</button> <a href="{url_for('fee_entry_bp.transaction_cancel_home')}">Show All</a></form>{f'<div class="msg">{html.escape(message)}</div>' if message else ''}<p>Latest 100 transactions. Cancelled records are retained for audit and excluded from fee calculations.</p><table><tr><th>Receipt</th><th>Adm Code</th><th>Student</th><th>Months</th><th>Date</th><th>Paid</th><th>Status</th><th>Action</th></tr>{
        table}</table></div></body></html>"""
    return render_template_string(page)


@fee_entry_bp.route("/home")
def fee_home(): return redirect(url_for("fee_entry_bp.fee_entry"))


@fee_entry_bp.route("/")
def fee_entry(): return render_template("fee_entry.html",
                                        adm_code=request.args.get("adm_code", "").strip(), months=MONTHS)


@fee_entry_bp.route("/autocomplete")
def autocomplete():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify([])
    pattern = re.escape(q)
    cur = master_col.find({"$or": [{"student_name": {"$regex": pattern, "$options": "i"}}, {"adm_code": {"$regex": pattern, "$options": "i"}}]}, {
                          "student_name": 1, "adm_code": 1, "class": 1, "section": 1, "sec": 1, "father_name": 1}).limit(10)
    return jsonify([{"student_name": x.get("student_name", ""), "adm_code": x.get("adm_code", ""), "class": x.get("class", ""), "section": x.get("section", x.get("sec", "")), "father_name": x.get("father_name", "")} for x in cur])


@fee_entry_bp.route("/student-photo/<adm_code>")
def student_photo(adm_code):
    if not session.get("user") or str(session.get("role", "")).lower() not in ("admin", "clerk"):
        return "Access denied", 403
    return photo_response(students_photos, adm_code)


def student_photo_url(student):
    adm_code = str(student.get("adm_code") or "").strip()
    if adm_code and students_photos.find_one({"_id": adm_code}, {"_id": 1}):
        return url_for("fee_entry_bp.student_photo", adm_code=adm_code)
    photo = str(student.get("photo") or "").strip().replace("\\", "/")
    filename = photo.rsplit("/", 1)[-1]
    if not filename or filename in (".", ".."):
        return ""
    if os.path.splitext(filename)[1].lower() not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        return ""
    return url_for("static", filename="uploads/" + filename)


@fee_entry_bp.route("/details")
def student_details():
    adm = request.args.get("adm_code", "").strip()
    s = master_col.find_one({"adm_code": adm})
    if not s:
        return jsonify({})
    summary = recalculate_student(adm) or {}
    s = master_col.find_one({"adm_code": adm}) or s
    p = month_paid_map(adm, s)
    return jsonify({"adm_code": adm, "photo_url": student_photo_url(s), "student_name": s.get("student_name", ""), "class": s.get("class", ""), "section": s.get("section", s.get("sec", "")), "father_name": s.get("father_name", ""), "total_fee": money(s.get("total_fee")), "paid_fee": money(summary.get("paid_fee", s.get("paid_fee", 0))), "balance_fee": money(summary.get("balance_fee", s.get("balance_fee", s.get("total_fee", 0)))), "paid_months": list(paid_months(adm, s, p)), "months": MONTHS})


@fee_entry_bp.route("/months")
def all_months():
    adm = request.args.get("adm_code", "").strip()
    s = master_col.find_one({"adm_code": adm})
    if not s:
        return jsonify({"error": "Student not found"}), 404
    p = month_paid_map(adm, s)
    result = {}
    for m in MONTHS:
        d = month_detail(s, m)
        paid = p[m]
        bal = round(max(d["total"]-paid, 0), 2)
        result[m] = {"month": m, "total": d["total"], "paid": paid, "balance": bal, "already_paid": bal <= 0,
                     "status": "Paid" if bal <= 0 else "Partial" if paid > 0 else "Unpaid", **{k: d[k] for k in HEADS}}
    return jsonify({"months": result})


@fee_entry_bp.route("/month_total")
def month_total():
    adm = request.args.get("adm_code", "").strip()
    m = request.args.get("month", "").strip()
    if m not in MONTHS:
        return jsonify({"error": "Invalid month"}), 400
    s = master_col.find_one({"adm_code": adm})
    if not s:
        return jsonify({"error": "Student not found"}), 404
    d = month_detail(s, m)
    paid = month_paid(adm, m)
    bal = round(max(d["total"]-paid, 0), 2)
    return jsonify({"month": m, "total": d["total"], "paid": paid, "balance": bal, "already_paid": bal <= 0, "status": "Paid" if bal <= 0 else "Partial" if paid > 0 else "Unpaid", **{k: d[k] for k in HEADS}})


@fee_entry_bp.route("/api/pay", methods=["POST"])
def api_pay():
    x = request.get_json(silent=True) or {}
    adm = str(x.get("adm_code", "")).strip()
    months = x.get("months") or []
    if isinstance(months, str):
        months = [months]
    try:
        amount = float(x.get("amount", 0) or 0)
        fine = float(x.get("late_fee", 0) or 0)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Invalid amount or late fee"}), 400
    if amount <= 0 or fine < 0:
        return jsonify({"success": False, "error": "Enter valid payment and late fee amounts"}), 400
    t, e = save_payment(adm, months, amount, str(
        x.get("mode", "Cash")), str(x.get("remark", "")), fine)
    if e:
        return jsonify({"success": False, "error": e}), 400
    student = master_col.find_one({"adm_code": adm}) or {}
    wa_ok, wa_info = send_fee_whatsapp(student, t)
    return jsonify({"success": True, "receipt_no": t["receipt_no"], "months": t["months"], "whatsapp_sent": wa_ok, "whatsapp_error": "" if wa_ok else wa_info, "amount_paid": t["amount_paid"], "paid_amount": t["paid_amount"], "balance_amount": t["balance_amount"], "paid": t["paid_amount"], "balance": t["balance_amount"], "student_balance": t["student_balance"], "head_totals": t.get("head_totals", {}), "is_balance_payment": t.get("is_balance_payment", False), "payment_type": t.get("payment_type", "New Payment"), "late_fee": t.get("late_fee", 0), "receipt_url": url_for("fee_entry_bp.reprint_receipt", receipt_no=t["receipt_no"])})


@fee_entry_bp.route("/receive", methods=["POST"])
def receive_payment():
    adm = request.form.get("adm_code", "").strip()
    months = request.form.getlist("months") or (
        [request.form.get("month", "").strip()] if request.form.get("month") else [])
    try:
        amount = float(request.form.get("amount", 0) or 0)
        fine = float(request.form.get("late_fee", 0) or 0)
    except (TypeError, ValueError):
        amount = fine = 0
    t, e = save_payment(adm, months, amount, request.form.get(
        "mode", "Cash"), request.form.get("remark", ""), fine)
    if e:
        flash(e, "error")
        return redirect(url_for("fee_entry_bp.fee_entry", adm_code=adm))
    student = master_col.find_one({"adm_code": adm}) or {}
    ok, info = send_fee_whatsapp(student, t)
    if not ok and info != "WhatsApp credentials not configured":
        print(f"WhatsApp fee confirmation failed for {adm}: {info}")
    school = get_school() or {}
    return render_template("receipt.html", school_name=school.get("school_name", "School"), school_address=school.get("address", ""), school_phone=school.get("phone", ""), **build_receipt_data(t))


@fee_entry_bp.route("/receipt/<receipt_no>")
def reprint_receipt(receipt_no):
    t = tran_collection.find_one({"receipt_no": receipt_no})
    if not t or transaction_is_cancelled(t):
        flash("Receipt not found or transaction cancelled", "error")
        return redirect(url_for("fee_entry_bp.fee_entry"))
    school = get_school() or {}
    return render_template("receipt.html", school_name=school.get("school_name", "School"), school_address=school.get("address", ""), school_phone=school.get("phone", ""), **build_receipt_data(t))


@fee_entry_bp.route("/api/details/<adm_code>")
def api_details(adm_code):
    s = master_col.find_one({"adm_code": adm_code})
    if not s:
        return jsonify({})
    summary = recalculate_student(adm_code) or {}
    s = master_col.find_one({"adm_code": adm_code}) or s
    p = month_paid_map(adm_code, s)
    return jsonify({"adm_code": adm_code, "photo_url": student_photo_url(s), "student_name": s.get("student_name", ""), "class": s.get("class", ""), "section": s.get("section", s.get("sec", "")), "father_name": s.get("father_name", ""), "total_fee": money(s.get("total_fee")), "paid_fee": summary["paid_fee"], "balance_fee": summary["balance_fee"], "paid_months": list(paid_months(adm_code, s, p)), "months": MONTHS, "head_paid": {h: money(s.get(f"{h}_paid", 0)) for h in HEADS}})


@fee_entry_bp.route("/api/month_total")
def api_month_total(): return month_total()


@fee_entry_bp.route("/next_month")
def next_month(): return jsonify(
    {"month": next_unpaid_month(request.args.get("adm_code", "").strip())})


@fee_entry_bp.route("/api/next_month/<adm_code>")
def api_next_month(adm_code): return jsonify(
    {"month": next_unpaid_month(adm_code)})
