from transport_schedule import transport_due
from flask import Blueprint, render_template, render_template_string, request, redirect, url_for, session, flash, jsonify
import os
import re
import html
import requests
from db import master_collection, counters_collection, tran_collection, master_col, get_school
from pymongo import ReturnDocument
from student_photo_store import photo_response, scoped_photo_response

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

from flask import Blueprint, request, session, abort, render_template_string, redirect, url_for
from db import master_collection, counters_collection, get_school
from pymongo import ReturnDocument
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timezone, timedelta, date
import secrets
from student_photo_store import photo_response
fee_entry_bp=Blueprint("fee_entry_bp",__name__)
MONTHS="April May June July August September October November December January February March".split()
from werkzeug.local import LocalProxy
# DAKSH SCHOOL WING INTEGRATION
from school_wing_receipts import allocate as allocate_wing_receipt, receipt_branding
# DAKSH GROUP PRINT BRANDING
from school_wing_print import payment_branding
from flask import g

def active_year():
    if not session.get("user") or session.get("role") not in ("admin", "clerk"):
        abort(403)
    sid = session.get("school_id") or "SCHOOL001"
    if "fee_active_year" not in g:
        sessions = list(db.academic_sessions.find({"school_id": sid, "status": "Active", "start_year": {"$gte": 2027}}).limit(2))
        if len(sessions) != 1:
            abort(409, description="Configure exactly one active academic session in Management.")
        a = sessions[0]
        year = a.get("start_year")
        if not isinstance(year, int) or a.get("session_name") != f"{year}-{year+1}":
            abort(409, description="Invalid academic session configuration.")
        g.fee_active_year = a["session_name"]
    return g.fee_active_year

# Request-local compatibility for existing report imports.
YEAR = LocalProxy(active_year)
IST=timezone(timedelta(hours=5,minutes=30))
db=master_collection.database
col=db.student_sessions
def cents(v):
    n=Decimal(str(v or 0))
    if not n.is_finite() or n<0 or n>100000000: raise ValueError("Invalid amount")
    return int((n*100).quantize(Decimal("1"),rounding=ROUND_HALF_UP))
def scope():
    if not session.get("user") or session.get("role") not in ("admin","clerk"): abort(403)
    return {"school_id":session.get("school_id") or "SCHOOL001","academic_session":active_year(),"status":"Active"}
def csrf():
    return session.setdefault("dynamic_fee_csrf",secrets.token_urlsafe(32))
def verify():
    if not secrets.compare_digest(csrf(),request.form.get("csrf","")): abort(403)
def roster(adm):
    return col.find_one({**scope(),"adm_code":adm})
def gross_rows(s):
    rows={}
    for m in MONTHS:
        rows[m]={k:int((Decimal(cents(h["amount"]))*Decimal(str(h["month_percent"].get(m,0)))/100).quantize(Decimal("1"),rounding=ROUND_HALF_UP)) for k,h in s["fee_heads"].items()}
    override=s.get("transport_monthly_due")
    if override is not None:
        for m in MONTHS:
            rows[m]["transport_fee"]=cents(override[m])
    return rows

def ledger(s):
    rows=gross_rows(s)
    discount=cents(s.get("discount"))
    gross=sum(sum(r.values()) for r in rows.values())
    if discount>gross: raise ValueError("Discount exceeds gross fee")
    # Allocate annual discount in chronological order, tuition first within each month.
    for r in rows.values():
        for k in sorted(r,key=lambda k:k!="tuition_fee"):
            d=min(discount,r[k]);r[k]-=d;discount-=d
    if sum(sum(r.values()) for r in rows.values())!=cents(s["total_fee"]): raise ValueError("Fee snapshot mismatch; review admission fee configuration")
    rows={"Previous Pending":{"previous_pending":cents(s.get("previous_pending_fee"))}, **rows}
    for t in s.get("fee_payments",[]):
        if t.get("is_cancelled"): continue
        for m,heads in t["allocation"].items():
            for k,v in heads.items():
                rows[m][k]-=v
                if rows[m][k]<0: raise ValueError("Payment ledger mismatch")
    return rows
def selection_breakdown(rows, requested):
    chosen=set(requested)
    indices=[i for i,m in enumerate(MONTHS) if m in chosen]
    earlier=set(MONTHS[:max(indices)])-chosen if indices else set()
    selected=[m for m in rows if (m in chosen or m in earlier or (indices and m=="Previous Pending")) and sum(rows[m].values())>0]
    parts={"session":0,"previous":0,"selected":0}
    for m in selected:
        key="session" if m=="Previous Pending" else "previous" if m in earlier else "selected"
        parts[key]+=sum(rows[m].values())
    return selected,parts

def head_payment_plan(rows, form):
    """Validate explicit month/head amounts against the fresh, locked ledger.
    Amounts are integer paise; no implicit earlier-month allocation in this mode.
    """
    allocation = {}
    fields = [key for key in form if key.startswith("head_amount:")]
    if not fields:
        raise ValueError("Select at least one fee head.")
    for field in fields:
        pieces = field.split(":", 2)
        if len(pieces) != 3 or len(form.getlist(field)) != 1:
            raise ValueError("Invalid or duplicate fee head selection.")
        _, month, head = pieces
        outstanding = rows.get(month, {}).get(head, 0)
        raw = form.get(field)
        if not isinstance(raw,str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?|\.[0-9]{1,2}", raw) or len(raw)>20:
            raise ValueError("Enter a valid amount with at most two decimal places.")
        value = Decimal(raw)
        if not value.is_finite() or value <= 0 or value * 100 != (value * 100).to_integral_value():
            raise ValueError("Enter a positive amount with at most two decimal places.")
        amount = cents(value)
        if amount <= 0 or amount > outstanding:
            raise ValueError("Fee head amount exceeds the current outstanding. Reload and retry.")
        allocation.setdefault(month, {})[head] = amount
    # Preserve the ledger's month/head order regardless of browser request order.
    allocation = {m: {h: allocation[m][h] for h in heads if h in allocation[m]}
                  for m, heads in rows.items() if m in allocation}
    parts = {"session": 0, "previous": 0, "selected": 0}
    for m, heads in allocation.items():
        parts["session" if m == "Previous Pending" else "selected"] += sum(heads.values())
    return allocation, parts


def balance(rows): return sum(sum(r.values()) for r in rows.values())
def fine(m):
    if m not in MONTHS:return 0
    i=MONTHS.index(m); month=(i+3)%12+1
    return max(0,(datetime.now(IST).date()-date(int(active_year()[:4])+(i>=9),month,10)).days)*500
def labels(s):return {**{k:h["name"] for k,h in s["fee_heads"].items()},"previous_pending":"Previous Session Dues"}
STYLE="""<style>body{font:14px Arial;background:#f4f6fa;color:#24354a;padding:18px}main{max-width:1100px;margin:auto;background:white;padding:24px;border-radius:12px}table{border-collapse:collapse;width:100%;margin:15px 0}td,th{padding:9px;border:1px solid #ddd;text-align:left}th{background:#eaf1fa}input,select,button{padding:8px;margin:4px}button{background:#174c85;color:white;border:0;border-radius:5px}img{width:90px;height:110px;object-fit:cover} .err{color:#b91c1c}@media print{button,form,.nav{display:none}}</style>"""
def page(body,**kw):return render_template_string(STYLE+"<main>"+body+"</main>",**kw)
@fee_entry_bp.route("/")
def fee_entry():
    q=request.args.get("q","").strip()
    import re
    query=scope()
    if q:query["$or"]=[{k:{"$regex":re.escape(q),"$options":"i"}} for k in ("adm_code","student_name")]
    students=list(col.find(query,{"adm_code":1,"student_name":1,"class":1,"sec":1}).limit(100))
    adm=request.args.get("adm_code","")
    s=roster(adm) if adm else None
    rows=ledger(s) if s else {}
    return page(TEMPLATE,students=students,s=s,rows=rows,labels=labels(s) if s else {},q=q,year=active_year(),csrf=csrf(),token=secrets.token_urlsafe(24),bal=balance(rows),fines={m:fine(m) for m in rows},error=request.args.get("error",""))
TEMPLATE="""
<h2>Dynamic Fee Entry — {{year}}</h2><p class="err">{{error}}</p>{% if request.args.get("saved")=="1" %}<p style="color:green">Payment saved. Receipt printing is not permitted.</p>{% endif %}
<label for="searchBox"><b>Search Student</b></label><br>
<input id="searchBox" value="{{q}}" placeholder="Student name / Admission Code..." autocomplete="off" style="width:100%;box-sizing:border-box;margin:4px 0">
<select id="studentList" size="5" aria-label="Search results" style="width:100%;box-sizing:border-box;margin:4px 0">{% if s %}<option value="{{s.adm_code}}" selected>{{s.student_name}} | {{s.adm_code}} | Class {{s.class}}</option>{% endif %}</select>
<p id="searchStatus" role="status"></p>
<script>
(()=>{const box=document.getElementById('searchBox'), list=document.getElementById('studentList'), status=document.getElementById('searchStatus');
let timer, seq=0;
const load=()=>{if(!list.value)return;const u=new URL({{url_for('.fee_entry')|tojson}},location.origin);u.searchParams.set('adm_code',list.value);u.searchParams.set('q',box.value.trim());location.href=u.href;};
list.addEventListener('change',load);
box.addEventListener('input',()=>{clearTimeout(timer);const id=++seq,q=box.value.trim();list.replaceChildren();status.textContent='';if(!q)return;
timer=setTimeout(async()=>{try{const u=new URL({{url_for('.live_student_search')|tojson}},location.origin);u.searchParams.set('q',q);const r=await fetch(u,{cache:'no-store'});if(!r.ok)throw Error();const data=await r.json();if(id!==seq)return;for(const x of data){list.add(new Option(`${x.student_name} | ${x.adm_code} | Class ${x.class} ${x.sec}`,x.adm_code));}list.selectedIndex=-1;status.textContent=data.length?'Select student':'No student found';if(data.length===1){list.selectedIndex=0;load();}}catch(e){if(id===seq)status.textContent='Search failed. Please retry.';}},200);});
})();
</script>
{% if s %}<img src="{{url_for('.student_photo',adm_code=s.adm_code)}}" onerror="this.style.display='none'"><h3>{{s.student_name}} — {{s.class}} {{s.sec}}</h3>
<p>Annual fee ₹{{'%.2f'|format(s.total_fee)}} | Annual discount ₹{{s.discount or 0}} | Previous session outstanding ₹{{"%.2f"|format(rows["Previous Pending"].values()|sum /100)}} | Balance ₹{{'%.2f'|format(bal/100)}}</p>
<form method="post" action="{{url_for('.receive_payment')}}"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="token" value="{{token}}"><input type="hidden" name="adm_code" value="{{s.adm_code}}">
<input type="hidden" name="fee_version" value="{{s.get('fee_version',0)}}"><input type="hidden" name="academic_session" value="{{year}}"><input type="hidden" name="student_record" value="{{s._id}}">
<label for="collectionType"><b>Payment selection</b></label>
<select id="collectionType" name="collection_type"><option value="month">Month Wise (existing)</option><option value="head">Head Wise / Partial</option></select>
<p id="selectionHint">Earlier outstanding is included automatically and paid first.</p>
<style>
main:has(.fee-grid){max-width:none;width:100%;box-sizing:border-box;padding:12px}
body:has(.fee-grid){margin:0;padding:8px}
.fee-grid{overflow-x:auto;max-width:100%}
.fee-grid table{width:100%;table-layout:fixed;margin:6px 0;font-size:13px}
.fee-grid th,.fee-grid td{padding:4px 3px;line-height:1.25;height:26px;box-sizing:border-box;overflow-wrap:anywhere}
.fee-grid th{font-size:12px;text-align:center;white-space:normal}
.fee-grid th:first-child{width:48px}.fee-grid th:nth-child(2){width:105px}.fee-grid th:last-child{width:12%}
.fee-grid td:not(:nth-child(2)){text-align:right;white-space:nowrap}
.fee-grid td:first-child{text-align:center}
.fee-grid input[type=checkbox]{width:12px;height:12px;padding:0;margin:0 0 0 3px;vertical-align:middle}
.head-control{display:inline;white-space:normal;margin:0}
.head-control[hidden],.month-control[hidden],.head-amount[hidden],.head-row[hidden]{display:none!important}
.head-amount{display:block;width:100%;min-width:0;box-sizing:border-box;padding:2px;margin:2px 0 0;font-size:11px}
.fee-grid td:has(.head-check:checked){background:#e9f8ef}
.fee-grid input:invalid{outline:1px solid #b91c1c}
.fee-grid .month-control{text-align:center}
@media(max-width:760px){.fee-grid table{min-width:760px}}
</style>
<div class="fee-grid"><table><tr><th>Select</th><th>Month</th>{% for k,n in labels.items() %}<th title="{{n}}">{{ {'admission_fee':'Adm. Fee','annual_fee':'Annual','devl_fee':'Dev. Fee','eclass':'E-Class','science':'Science','transport_fee':'Trans. Fee','tuition_fee':'Tuition','computer':'Computer','kgarten':'KG Fee','previous_pending':'Prev. Dues'}.get(k,n) }}</th>{% endfor %}<th>Outstanding</th></tr>
{% for m,r in rows.items() %}{% set total=r.values()|sum %}<tr><td><input class="month-control" type="checkbox" name="months" value="{{m}}" data-due="{{total}}" data-fine="{{fines[m]}}" {% if not total %}disabled{% endif %}><input type="checkbox" class="head-row" data-month="{{m}}" aria-label="Select all fees for {{m}}" hidden disabled></td><td>{{"Prev. Dues" if m=="Previous Pending" else m}}</td>{% for k,n in labels.items() %}{% set v=r.get(k,0) %}<td>{{'%.2f'|format(v/100)}}{% if v>0 %}<span class="head-control" hidden><input type="checkbox" class="head-check" aria-label="Select {{m}} {{n}}" data-month="{{m}}" data-fine="{{fines[m]}}" data-due="{{v}}" disabled><input type="number" class="head-amount" name="head_amount:{{m}}:{{k}}" aria-label="Pay amount for {{m}} {{n}}" min="0.01" max="{{'%.2f'|format(v/100)}}" step="0.01" value="{{'%.2f'|format(v/100)}}" disabled hidden></span>{% endif %}</td>{% endfor %}<td>{{'%.2f'|format(total/100)}}</td></tr>{% endfor %}</table></div>
<div style="background:#eef5ff;padding:12px;border-radius:8px"><p>Previous Session Dues: ₹<output id="sessionDue">0.00</output> | Previous Months Dues: ₹<output id="previousDue">0.00</output> | Selected Fee: ₹<output id="selectedDue">0.00</output></p><b>Total Payable: ₹<output id="due">0.00</output></b><p>Session balance after payment (excluding late fine): ₹<output id="remainingDue">{{'%.2f'|format(bal/100)}}</output></p><p id="feeHint">Earlier outstanding is included automatically and paid first.</p></div><label>Paid ₹<input id="amount" name="amount" type="number" min=".01" step=".01" required></label><label>Late fine ₹<input id="fine" name="fine" type="number" min="0" step=".01" value="0" required></label><select name="mode" id="paymentMode"><option>Cash</option><option>Online</option><option>Cheque</option><option>UPI</option></select>
<span id="referenceFields" hidden><label id="referenceLabel" for="paymentReference">Transaction Number</label><input id="paymentReference" name="payment_reference" maxlength="80" disabled></span>
<span id="chequeFields" hidden><label>Cheque Number<input name="cheque_number" maxlength="40" disabled></label><label>Cheque Date<input type="date" name="cheque_date" disabled></label><label>Bank Name<input name="bank_name" maxlength="100" disabled></label><label>Branch Name<input name="branch_name" maxlength="100" disabled></label></span>
<script>(()=>{const mode=document.getElementById('paymentMode');function update(){const ref=['Online','UPI'].includes(mode.value),ch=mode.value==='Cheque';document.getElementById('referenceLabel').textContent=mode.value==='UPI'?'UPI Transaction Number':'Transaction Number';for(const [id,active] of [['referenceFields',ref],['chequeFields',ch]]){const el=document.getElementById(id);el.hidden=!active;el.querySelectorAll('input').forEach(x=>{x.disabled=!active;x.required=active&&x.name!=='branch_name';});}}mode.addEventListener('change',update);update();})();</script><input name="remark" placeholder="Remark">{% if module_allowed('fee_entry_bp','add') %}<button>Save Payment</button>{% else %}<p>View only — saving is not permitted.</p>{% endif %}</form>
<script>
(()=>{
const boxes=[...document.querySelectorAll('[name=months]')], order={{rows.keys()|list|tojson}};
const type=document.getElementById('collectionType'), amount=document.getElementById('amount'), fine=document.getElementById('fine');
const checks=[...document.querySelectorAll('.head-check')], rowChecks=[...document.querySelectorAll('.head-row')], totalBalance={{bal|tojson}};
const rupees=v=>(v/100).toFixed(2);
function updateRemaining(){const paid=Math.round(Number(amount.value)*100)||0;document.getElementById('remainingDue').value=rupees(Math.max(0,totalBalance-paid));}
function syncRows(){
 for(const row of rowChecks){
   const matching=checks.filter(x=>x.dataset.month===row.dataset.month);
   row.checked=matching.length>0&&matching.every(x=>x.checked);
   row.indeterminate=!row.checked&&matching.some(x=>x.checked);
 }
}
function updateDue(){
 syncRows();
 let sessionDue=0,previousDue=0,selectedDue=0,f=0;
 if(type.value==='head'){
   const fineMonths=new Map();
   for(const x of checks){
     if(!x.checked)continue;
     const input=x.parentElement.querySelector('.head-amount');
     if(!input.checkValidity())continue;
     const d=Math.round(Number(input.value)*100);
     if(x.dataset.month==='Previous Pending')sessionDue+=d;else selectedDue+=d;
     fineMonths.set(x.dataset.month,Number(x.dataset.fine));
   }
   f=[...fineMonths.values()].reduce((a,b)=>a+b,0);
 }else{
   const chosen=boxes.filter(x=>x.checked), last=Math.max(-1,...chosen.filter(x=>x.value!=='Previous Pending').map(x=>order.indexOf(x.value)));
   for(const x of boxes){
     if(x.disabled)continue;
     const earlier=last>=0&&order.indexOf(x.value)<last;
     if(!x.checked&&!earlier)continue;
     const d=Number(x.dataset.due);
     if(x.value==='Previous Pending')sessionDue+=d;else if(x.checked)selectedDue+=d;else previousDue+=d;
     f+=Number(x.dataset.fine);
   }
 }
 const total=sessionDue+previousDue+selectedDue;
 for(const [id,v] of Object.entries({sessionDue,previousDue,selectedDue,due:total}))document.getElementById(id).value=rupees(v);
 amount.value=rupees(total);amount.max=rupees(total);fine.value=rupees(f);updateRemaining();
}
function switchType(){
 const head=type.value==='head';
 document.querySelectorAll('.month-control').forEach(x=>x.hidden=head);
 boxes.forEach(x=>{x.disabled=head||Number(x.dataset.due)===0;});
 rowChecks.forEach(row=>{row.hidden=!head;row.disabled=!head||!checks.some(x=>x.dataset.month===row.dataset.month);});
 checks.forEach(x=>{x.disabled=!head;x.parentElement.hidden=!head;const input=x.parentElement.querySelector('.head-amount');input.hidden=!head||!x.checked;input.disabled=input.hidden;input.required=!input.disabled;});
 amount.readOnly=head;
 document.getElementById('selectionHint').textContent=head?'Tick the exact fee heads to pay. Edit any selected amount for partial payment.':'Earlier outstanding is included automatically and paid first.';
 document.getElementById('feeHint').textContent=head?'Only ticked amounts are collected. Unticked or partially paid fees remain in their original months. Existing late fine is calculated once per selected month for this receipt and remains editable.':'Earlier outstanding is included automatically and paid first.';
 updateDue();
}
boxes.forEach(x=>x.addEventListener('change',updateDue));
checks.forEach(x=>{const input=x.parentElement.querySelector('.head-amount');x.addEventListener('change',()=>{input.disabled=!x.checked;input.hidden=!x.checked;input.required=x.checked;updateDue();});input.addEventListener('input',updateDue);});
rowChecks.forEach(row=>row.addEventListener('change',()=>{const select=row.checked;for(const x of checks.filter(x=>x.dataset.month===row.dataset.month)){x.checked=select;const input=x.parentElement.querySelector('.head-amount');input.disabled=!select;input.hidden=!select;input.required=select;}updateDue();}));
type.addEventListener('change',switchType);amount.addEventListener('input',updateRemaining);switchType();
})();
</script>{% endif %}
"""
@fee_entry_bp.route("/student-photo/<adm_code>")
def student_photo(adm_code):
    student=roster(adm_code)
    if not student:abort(404)
    return scoped_photo_response(db.students_photos,student)
def payment_saved(receipt_no, adm):
    from security_admin import permitted
    if permitted('receipt_bp','print'):
        return redirect(url_for('.reprint_receipt',receipt_no=receipt_no))
    return redirect(url_for('.fee_entry',adm_code=adm,saved='1'))

@fee_entry_bp.route("/receive",methods=["POST"])
def receive_payment():
    verify()
    adm=request.form.get("adm_code","")
    s=roster(adm)
    if not s:abort(404)
    from parent_payment_lock import payment_lock, PaymentBusy
    try:
        with payment_lock(db,s):
            fresh=roster(adm)
            if not fresh or fresh['_id']!=s['_id']:abort(409)
            return receive_payment_locked(adm,fresh)
    except PaymentBusy as e:
        return redirect(url_for(".fee_entry",adm_code=adm,error=str(e)))

def receive_payment_locked(adm,s):
    token=request.form.get("token","")
    try:
        if not token:raise ValueError("Missing payment token")
        for t in s.get("fee_payments",[]):
            if t["token"]==token:return payment_saved(t["receipt_no"],adm)
        rows=ledger(s)
        collection_type=request.form.get("collection_type","month")
        if collection_type not in ("month","head"):
            raise ValueError("Invalid payment selection")
        if collection_type=="head":
            if request.form.get("academic_session")!=active_year() or request.form.get("fee_version")!=str(s.get("fee_version",0)) or request.form.get("student_record")!=str(s["_id"]):
                raise ValueError("Student ledger or academic session changed. Reload before retrying.")
            allocation,parts=head_payment_plan(rows,request.form)
            selected=list(allocation)
            due=sum(sum(h.values()) for h in allocation.values())
        else:
            if any(k.startswith("head_amount:") for k in request.form):
                raise ValueError("Choose Head Wise payment to submit individual amounts.")
            selected,parts=selection_breakdown(rows,request.form.getlist("months"))
            due=sum(sum(rows[m].values()) for m in selected)
        paid=cents(request.form.get("amount"));late=cents(request.form.get("fine"))
        mode=request.form.get("mode")
        if not 0<paid<=due or mode not in ("Cash","Online","Cheque","UPI") or (collection_type=="head" and paid!=due):raise ValueError("Invalid payment")
        details={}
        if mode in ("Online","UPI"):
            ref=request.form.get("payment_reference","").strip()
            if not ref or len(ref)>80:raise ValueError("Enter valid transaction number")
            details["payment_reference"]=ref
        elif mode=="Cheque":
            for key,limit in (("cheque_number",40),("cheque_date",10),("bank_name",100),("branch_name",100)):
                value=request.form.get(key,"").strip()
                if len(value)>limit or (not value and key!="branch_name"):raise ValueError("Enter valid "+key.replace("_"," "))
                details[key]=value
            date.fromisoformat(details["cheque_date"])
        if collection_type=="month":
            left=paid;allocation={}
            for m in selected:
                for k,v in rows[m].items():
                    part=min(left,v);left-=part
                    if part:allocation.setdefault(m,{})[k]=part
        heads={}
        for amounts in allocation.values():
            for k,v in amounts.items():
                heads[k]=heads.get(k,0)+v
        if sum(heads.values())!=paid:
            raise ValueError("Payment allocation mismatch")
        from payment_guard import conflict
        blocked=conflict(db,s,allocation)
        if blocked:raise ValueError(blocked)
        if mode in ("Online","UPI") and col.find_one({"school_id":s["school_id"],"fee_payments.payment_details.payment_reference":details["payment_reference"]}):
            raise ValueError("Transaction reference already recorded. Review the existing receipt.")
        wing=allocate_wing_receipt(db,s,next_receipt)
        payment_now=datetime.now(IST)
        t={"token":token,**wing,"adm_code":adm,"student_name":s["student_name"],"class":s["class"],"section":s["sec"],"months":selected,"due_breakdown":parts,"payment_details":details,"allocation":allocation,"heads":heads,"labels":labels(s),"paid":paid,"late":late,"due":due,"date":payment_now.replace(tzinfo=None),"date_utc":payment_now.astimezone(timezone.utc),"date_ist":payment_now.isoformat(timespec="seconds"),"mode":mode,"remark":request.form.get("remark","")[:500],"collected_by":session["user"],"is_cancelled":False}
        if collection_type=="head":
            t["collection_type"]="head"
            t["student_balance_after"] = balance(rows)-paid
        version=s.get("fee_version",0)
        filt={**scope(),"_id":s["_id"],"fee_payments.token":{"$ne":token}}
        filt["fee_version"]=version if "fee_version" in s else {"$exists":False}
        newbal=balance(rows)-paid
        res=col.update_one(filt,{"$push":{"fee_payments":t},"$inc":{"fee_version":1},"$set":{"paid_fee":(cents(s["total_fee"])+cents(s.get("previous_pending_fee"))-newbal)/100,"balance_fee":newbal/100}})
        if not res.modified_count:raise ValueError("Student ledger changed. Reload before retrying.")
        return payment_saved(t["receipt_no"],adm)
    except (ValueError,ArithmeticError) as e:return redirect(url_for(".fee_entry",adm_code=adm,error=str(e)))
def records(adm=None):
    q=scope()
    if adm:q["adm_code"]=adm
    return sorted([t for s in col.find(q,{"fee_payments":1}) for t in s.get("fee_payments",[])],key=lambda t:t["date"],reverse=True)
@fee_entry_bp.route("/receipt/<receipt_no>")
def reprint_receipt(receipt_no):
    t=next((t for t in records() if t["receipt_no"]==receipt_no),None)
    if not t:abort(404)
    if t.get("is_cancelled"):return "Receipt cancelled",410
    return render_template_string(RECEIPT_TEMPLATE,t=t,school=payment_branding(db,scope()["school_id"],t,get_school(scope()["school_id"])),year=active_year())

RECEIPT_TEMPLATE="""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Fee Receipt {{t.receipt_no}}</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#edf2f7;color:#183047;font:14px Arial,sans-serif}.receipt{max-width:740px;margin:24px auto;background:white;border:1px solid #cbd5e1;border-radius:12px;overflow:hidden}.header{padding:24px;text-align:center;border-top:7px solid #174c85;border-bottom:2px solid #174c85}.header h1{font-size:24px;margin:0 0 8px}.header p{margin:4px}.body{padding:22px}.heading{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #cbd5e1;padding-bottom:12px}.heading h2{margin:0;color:#174c85}.meta{display:grid;grid-template-columns:1fr 1fr;gap:10px;padding:15px 0}.meta b{display:block;font-size:11px;color:#526579;text-transform:uppercase;margin-bottom:3px}table{width:100%;border-collapse:collapse;margin:12px 0}th,td{padding:9px;border-bottom:1px solid #dbe3eb;text-align:left}th{background:#edf3fa}td:last-child,th:last-child{text-align:right}.summary{margin-left:auto;max-width:390px}.total{background:#174c85;color:white;padding:15px;display:flex;justify-content:space-between;font-size:18px;font-weight:bold}.footer{display:flex;justify-content:space-between;align-items:end;margin-top:35px}.signature{border-top:1px solid #526579;padding-top:6px}.actions{text-align:center;margin:15px}button{background:#174c85;color:white;border:0;padding:10px 22px;border-radius:6px;cursor:pointer}@page{size:A4 portrait;margin:7mm 8mm}
@media print{
html,body{margin:0;padding:0;background:white;font-size:10px}
.receipt{width:194mm;max-width:100%;margin:0;border:1px solid #cbd5e1;border-radius:4px;overflow:visible}
.header{padding:5px 8px;border-top:4px solid #174c85}.header h1{font-size:17px;margin:0 0 2px}.header p{margin:1px}
.body{padding:6px 10px}.heading{padding-bottom:4px}.heading h2{font-size:14px}
.meta{grid-template-columns:repeat(4,minmax(0,1fr));gap:4px 8px;padding:5px 0}.meta b{font-size:8px;margin-bottom:1px}
table{margin:4px 0}th,td{padding:2px 5px;line-height:1.15}.summary{max-width:100%;margin:4px 0}
.total{background:white;color:#183047;border:1px solid #174c85;padding:5px;font-size:13px}
.footer{margin-top:10px}.signature{padding-top:3px}.body p{margin:3px 0;overflow-wrap:anywhere}.actions{display:none}tr{break-inside:avoid}
}@media screen and (max-width:500px){.receipt{margin:8px}.body{padding:12px}}
</style></head><body><article class="receipt"><header class="header">{% if school.logo_data %}<img src="{{school.logo_data}}" alt="School logo" style="display:block;max-width:130px;max-height:66px;object-fit:contain;margin:0 auto 6px">{% endif %}<h1>{{school.school_name or school.name or 'School'}}</h1><p>{{school.address or school.school_address or ''}}</p><p>{{school.phone or school.school_phone or ''}} {% if school.email %} | {{school.email}}{% endif %}</p>{% if school.get("affiliation_no") %}<p>Affiliation / Registration: {{school.affiliation_no}}</p>{% endif %}</header><div class="body">
<div class="heading"><h2>FEE RECEIPT</h2><strong>Session {{year}}</strong></div>
<div class="meta"><div><b>Receipt No.</b>{{t.receipt_no}}</div><div><b>Date &amp; Time</b>{{t.date.strftime('%d-%m-%Y %I:%M:%S %p')}}</div><div><b>Student Name</b>{{t.student_name}}</div><div><b>Admission No.</b>{{t.adm_code}}</div><div><b>Class / Section</b>{{t.class}} {{t.section}}</div><div><b>Payment Mode</b>{{t.mode}}</div>{% set pd=t.get('payment_details',{}) %}{% if pd.get('payment_reference') %}<div><b>Transaction Number</b>{{pd.payment_reference}}</div>{% endif %}{% if pd.get('cheque_number') %}<div><b>Cheque Number / Date</b>{{pd.cheque_number}} / {{pd.cheque_date}}</div><div><b>Bank / Branch</b>{{pd.bank_name}}{% if pd.branch_name %} / {{pd.branch_name}}{% endif %}</div>{% endif %}<div><b>Fee Periods</b>{{t.months|join(', ')|replace('Previous Pending','Previous Session Dues')}}</div><div><b>Collected By</b>{{t.collected_by}}</div></div>
<table><thead><tr>{% if t.get('collection_type')=='head' %}<th>Month</th>{% endif %}<th>Fee Head</th><th>Amount Paid</th></tr></thead><tbody>{% if t.get('collection_type')=='head' %}{% for m,heads in t.allocation.items() %}{% for k,v in heads.items() %}<tr><td>{{m|replace('Previous Pending','Previous Session Dues')}}</td><td>{{t.labels.get(k,k)}}</td><td>₹{{'%.2f'|format(v/100)}}</td></tr>{% endfor %}{% endfor %}{% else %}{% for k,v in t.heads.items() %}<tr><td>{{'Previous Session Dues' if k=='previous_pending' else t.labels.get(k,k)}}</td><td>₹{{'%.2f'|format(v/100)}}</td></tr>{% endfor %}{% endif %}</tbody></table>
<table class="summary">{% if t.due_breakdown is defined %}<tr><td>Previous Session Dues</td><td>₹{{'%.2f'|format(t.due_breakdown.session/100)}}</td></tr><tr><td>Previous Months Dues</td><td>₹{{'%.2f'|format(t.due_breakdown.previous/100)}}</td></tr><tr><td>{{"Selected Fee Heads" if t.get("collection_type")=="head" else "Selected Months Fee"}}</td><td>₹{{'%.2f'|format(t.due_breakdown.selected/100)}}</td></tr>{% endif %}<tr><th>Total Payable</th><td>₹{{'%.2f'|format(t.due/100)}}</td></tr><tr><td>Fee Paid</td><td>₹{{'%.2f'|format(t.paid/100)}}</td></tr>{% if t.get("collection_type")=="head" %}<tr><td>Session balance after payment (including future dues)</td><td>₹{{'%.2f'|format(t.student_balance_after/100)}}</td></tr>{% else %}<tr><td>Remaining Balance</td><td>₹{{'%.2f'|format((t.due-t.paid)/100)}}</td></tr>{% endif %}<tr><td>Late Fine</td><td>₹{{'%.2f'|format(t.late/100)}}</td></tr></table>
<div class="total"><span>TOTAL RECEIVED</span><span>₹{{'%.2f'|format((t.paid+t.late)/100)}}</span></div>{% if t.remark %}<p>Remark: {{t.remark}}</p>{% endif %}<div class="footer"><small>Computer-generated fee receipt</small><span class="signature">Cashier Signature</span></div></div></article><div class="actions"><button onclick="window.print()">Print Receipt</button></div></body></html>"""

def cancel_fee_locked(s,receipt,reason,fail):
    t=next((t for t in s.get("fee_payments",[]) if t["receipt_no"]==receipt and not t.get("is_cancelled")),None)
    if not t: return fail("Receipt already cancelled or not found.")
    try:
        newbal=balance(ledger(s))+t["paid"]
        total=cents(s["total_fee"])+cents(s.get("previous_pending_fee"))
        if not 0<=newbal<=total: raise ValueError("Invalid balance")
    except (ValueError,ArithmeticError,KeyError):
        return fail("Ledger mismatch. Cancellation not performed.")
    query={**scope(),"_id":s["_id"],"fee_version":s.get("fee_version",{"$exists":False}),"fee_payments":{"$elemMatch":{"receipt_no":receipt,"is_cancelled":{"$ne":True}}}}
    cancel_now=datetime.now(IST)
    res=col.update_one(query,{"$set":{"fee_payments.$.is_cancelled":True,"fee_payments.$.status":"Cancelled","fee_payments.$.cancelled_by":session["user"],"fee_payments.$.cancelled_at":cancel_now.replace(tzinfo=None),"fee_payments.$.cancelled_at_utc":cancel_now.astimezone(timezone.utc),"fee_payments.$.cancelled_at_ist":cancel_now.isoformat(timespec="seconds"),"fee_payments.$.cancellation_reason":reason,"balance_fee":newbal/100,"paid_fee":(total-newbal)/100},"$inc":{"fee_version":1}})
    if not res.modified_count: return fail("Ledger changed. Reload and retry.")
    # Bank settlement is separate from cancelling a school receipt. Reopen
    # linked Parent orders for reconciliation, preserving the original bank ID.
    details=t.get("payment_details") or {}
    identity={"school_id":s["school_id"],"academic_session":s["academic_session"],"student_id":s["_id"]}
    for collection in (db.parent_payment_orders,db.direct_upi_requests):
        collection.update_many({**identity,"receipt_no":receipt,"status":"posted"},{"$set":{"status":"needs_review","reconciliation_reason":"school_receipt_cancelled"}})
    return redirect(url_for(".transaction_cancel_home",success=receipt+" cancelled successfully."))

@fee_entry_bp.route("/transactions", methods=["GET","POST"])
def transaction_cancel_home():
    if not admin_only(): abort(403)
    scope()
    if request.method=="POST":
        verify()
        reason=request.form.get("reason","").strip()
        receipt=request.form.get("receipt_no","").strip()
        def fail(msg):
            return redirect(url_for(".transaction_cancel_home",error=msg))
        if not reason or len(reason)>500: return fail("Valid cancellation reason required.")
        s=roster(request.form.get("adm_code","").strip())
        if not s: abort(404)
        from parent_payment_lock import payment_lock, PaymentBusy
        try:
            with payment_lock(db,s):
                fresh=roster(s["adm_code"])
                if not fresh or fresh["_id"]!=s["_id"]:return fail("Student record changed. Reload.")
                return cancel_fee_locked(fresh,receipt,reason,fail)
        except PaymentBusy as exc:
            return fail(str(exc))
    rows=records()
    for t in rows:
        pd=t.get("payment_details") or {}
        t["display_details"]=(pd.get("payment_reference") if t.get("mode") in ("Online","UPI") else ", ".join(str(pd[k]) for k in ("cheque_number","cheque_date","bank_name","branch_name") if pd.get(k)) if t.get("mode")=="Cheque" else "") or "-"
    active=[t for t in rows if not t.get("is_cancelled")]
    cancelled=[t for t in rows if t.get("is_cancelled")]
    return page(CANCEL_TEMPLATE,rows=rows,year=active_year(),school=get_school(scope()["school_id"]) or {},csrf=csrf(),active_count=len(active),cancelled_count=len(cancelled),net=sum(t["paid"]+t["late"] for t in active),cancelled_total=sum(t["paid"]+t["late"] for t in cancelled),success=request.args.get("success",""),error=request.args.get("error",""))

CANCEL_TEMPLATE = """
<style>
main{max-width:1600px}.school-header{text-align:center}.school-header h2{color:#174c85;margin:5px}.summary-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:15px 0}.summary-card{background:#eef4ff;padding:12px;border-radius:8px;text-align:center}.summary-card strong{display:block;font-size:20px;margin-top:6px}.search-bar{display:flex;gap:8px}.search-bar input{flex:1}.table-wrap{overflow-x:auto}th,td{font-size:11px;padding:6px;overflow-wrap:anywhere}.cancelled-row{background:#fff0f0}.status-active{color:#15803d;font-weight:bold}.status-cancelled,.err{color:#b91c1c;font-weight:bold}.cancel-button{background:#b91c1c}.bottom-actions{text-align:center}.success-msg{color:#166534;background:#dcfce7;padding:10px}dialog{border:1px solid #ccc;border-radius:10px;padding:24px;width:420px;max-width:85vw}dialog::backdrop{background:#0007}textarea{width:100%;box-sizing:border-box;padding:10px;margin:10px 0}@page{size:A4 landscape;margin:8mm}@media print{body,main{background:white;padding:0;margin:0;max-width:none}.no-print,dialog{display:none!important}.table-wrap{overflow:visible}th,td{font-size:9px;padding:4px}thead{display:table-header-group}tr{break-inside:avoid}.summary-card strong{font-size:14px}}
</style>
<div class="school-header"><h2>{{school.school_name or school.name or 'School'}}</h2><p>{{school.address or school.school_address or ''}}</p><h3>TRANSACTION CANCELLATION</h3><p>Academic Session: {{year}}</p></div>
{% if success %}<p class="success-msg">{{success}}</p>{% endif %}{% if error %}<p class="err">{{error}}</p>{% if request.args.get("saved")=="1" %}<p style="color:green">Payment saved. Receipt printing is not permitted.</p>{% endif %}{% endif %}
<div class="summary-grid"><div class="summary-card">Active Receipts<strong>{{active_count}}</strong></div><div class="summary-card">Cancelled Receipts<strong>{{cancelled_count}}</strong></div><div class="summary-card">Net Collection<strong>₹{{'%.2f'|format(net/100)}}</strong></div><div class="summary-card">Cancelled Amount<strong>₹{{'%.2f'|format(cancelled_total/100)}}</strong></div></div>
<p>Summary: entire academic session. Table: current search/filter.</p>
<div class="search-bar no-print"><input id="searchBox" placeholder="Search Receipt No / Admission No / Student Name" autocomplete="off"><select id="statusFilter"><option value="">All Transactions</option><option value="active">Active</option><option value="cancelled">Cancelled</option></select></div>
<div class="table-wrap"><table id="transactionTable"><thead><tr><th>Receipt No</th><th>Date &amp; Time</th><th>Adm Code</th><th>Student Name</th><th>Class / Sec</th><th>Months</th><th>Fee Paid</th><th>Late Fine</th><th>Received</th><th>Mode</th><th>Payment Details</th><th>Status</th><th>Cancellation Reason</th><th>Cancelled By</th><th>Cancelled On</th><th class="no-print">Action</th></tr></thead><tbody>
{% for t in rows %}<tr class="{{'cancelled-row' if t.is_cancelled else ''}}" data-search="{{t.receipt_no}} {{t.adm_code}} {{t.student_name}}" data-status="{{'cancelled' if t.is_cancelled else 'active'}}"><td>{{t.receipt_no}}</td><td>{{t.date.strftime('%d-%m-%Y %I:%M:%S %p')}}</td><td>{{t.adm_code}}</td><td>{{t.student_name}}</td><td>{{t.class}} {{t.section}}</td><td>{{t.months|join(', ')|replace('Previous Pending','Previous Session')}}</td><td>{{'%.2f'|format(t.paid/100)}}</td><td>{{'%.2f'|format(t.late/100)}}</td><td>{{'%.2f'|format((t.paid+t.late)/100)}}</td><td>{{t.mode}}</td><td>{{t.display_details}}</td><td class="{{'status-cancelled' if t.is_cancelled else 'status-active'}}">{{'Cancelled' if t.is_cancelled else 'Active'}}</td><td>{{t.cancellation_reason or '-'}}</td><td>{{t.cancelled_by or '-'}}</td><td>{{t.cancelled_at.strftime('%d-%m-%Y %I:%M:%S %p') if t.cancelled_at else '-'}}</td><td class="no-print">{% if not t.is_cancelled %}<button type="button" class="cancel-button" data-receipt="{{t.receipt_no}}" data-adm="{{t.adm_code}}" data-name="{{t.student_name}}" data-amount="{{'%.2f'|format((t.paid+t.late)/100)}}" onclick="openCancel(this)">Cancel</button>{% else %}-{% endif %}</td></tr>{% endfor %}
</tbody></table></div><p id="emptyResults" hidden>No matching transactions.</p>
<div class="bottom-actions no-print"><button onclick="window.print()">Print Transaction Report</button></div>
<dialog id="cancelDialog"><h3>Confirm Transaction Cancellation</h3><p id="receiptInfo"></p><p>This will reverse the fee payment and restore outstanding balance. It does not issue a bank refund.</p><form method="post" id="cancelForm"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="adm_code" id="cancelAdm"><input type="hidden" name="receipt_no" id="cancelReceipt"><label for="cancelReason"><b>Cancellation Reason</b></label><textarea name="reason" id="cancelReason" rows="3" maxlength="500" required></textarea><button type="submit" class="cancel-button">Confirm Cancellation</button><button type="button" onclick="document.getElementById('cancelDialog').close()">Close</button></form></dialog>
<script>
const searchBox=document.getElementById('searchBox'),statusFilter=document.getElementById('statusFilter');
function filterRows(){const q=searchBox.value.trim().toLowerCase(),status=statusFilter.value;let count=0;document.querySelectorAll('#transactionTable tbody tr').forEach(row=>{const match=row.dataset.search.toLowerCase().includes(q)&&(!status||row.dataset.status===status);row.style.display=match?'':'none';if(match)count++;});document.getElementById('emptyResults').hidden=count!==0;}
searchBox.addEventListener('input',filterRows);statusFilter.addEventListener('change',filterRows);filterRows();
function openCancel(button){document.getElementById('cancelAdm').value=button.dataset.adm;document.getElementById('cancelReceipt').value=button.dataset.receipt;document.getElementById('receiptInfo').textContent=button.dataset.receipt+' | '+button.dataset.name+' | ₹'+button.dataset.amount;document.getElementById('cancelReason').value='';document.getElementById('cancelDialog').showModal();}
document.getElementById('cancelForm').addEventListener('submit',function(e){if(!document.getElementById('cancelReason').value.trim()){e.preventDefault();alert('Please enter cancellation reason.');return;}this.querySelector('[type=submit]').disabled=true;});
</script>
"""

def report(title,rows,cancel=False):
    keys={k:t["labels"].get(k,k) for t in rows for k in t["heads"]}
    active=[t for t in rows if not t.get("is_cancelled")]
    return page("""<h2>{{title}} — {{year}}</h2><table><tr><th>Receipt</th><th>Student</th><th>Months</th>{% for k,n in keys.items() %}<th>{{n}}</th>{% endfor %}<th>Fine</th><th>Received</th><th>Status</th><th>Action</th></tr>{% for t in rows %}<tr><td>{{t.receipt_no}}</td><td>{{t.adm_code}} {{t.student_name}}</td><td>{{t.months|join(', ')}}</td>{% for k in keys %}<td>{{t.heads.get(k,0)/100}}</td>{% endfor %}<td>{{t.late/100}}</td><td>{{(t.paid+t.late)/100}}</td><td>{{'Cancelled' if t.is_cancelled else 'Active'}}</td><td>{% if not t.is_cancelled %}{% if module_allowed('receipt_bp','print') %}<a href="{{url_for('fee_entry_bp.reprint_receipt',receipt_no=t.receipt_no)}}">Print</a>{% endif %}{% if cancel %}<form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="adm_code" value="{{t.adm_code}}"><input type="hidden" name="receipt_no" value="{{t.receipt_no}}"><input name="reason" required placeholder="Reason"><button>Cancel</button></form>{% endif %}{% endif %}</td></tr>{% endfor %}</table><p>Net received ₹{{total/100}}</p>""",title=title,year=active_year(),rows=rows,keys=keys,total=sum(t["paid"]+t["late"] for t in active),cancel=cancel,csrf=csrf())

@fee_entry_bp.route("/home")
def fee_home(): return redirect(url_for(".fee_entry"))

def next_receipt():
    c = counters_collection.find_one_and_update({"_id": "receipt_number"}, {
                                                "$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
    return f"REC-{c['seq']:05d}"

@fee_entry_bp.route("/live-student-search")
def live_student_search():
    query=scope()
    q=request.args.get("q","").strip()[:100]
    if not q:
        return jsonify([])
    query["$or"]=[{k:{"$regex":re.escape(q),"$options":"i"}} for k in ("adm_code","student_name")]
    return jsonify([{k:str(x.get(k) or "") for k in ("adm_code","student_name","class","sec")} for x in col.find(query,{"adm_code":1,"student_name":1,"class":1,"sec":1}).limit(100)])
