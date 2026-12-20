"""Session-aware reports for Daksh D ERP (Utils > Class Report).

Keep the existing classrpt_bp endpoint and /classwise/ registration in main.py.
All reads use the same active-school roster and fee ledger as Fee Entry.
No student, fee, or transport data is changed by this module.
"""
from collections import Counter
from datetime import datetime
import re

from flask import Blueprint, abort, current_app, render_template_string, request, session
from pymongo.errors import PyMongoError
from werkzeug.exceptions import HTTPException

from fee_entry import MONTHS, IST, col, scope, cents, gross_rows, ledger

classrpt_bp = Blueprint("classrpt_bp", __name__)

COUNT = "Total Student in School"
CLASS = "Class Wise Report"
TRANSPORT = "Transport Report"
ACTIONS = (CLASS, COUNT, TRANSPORT)

# Fetch just the fields used by the report or necessary for the existing fee ledger.
# In particular, admission passwords, Aadhaar, photos and parent salaries are not read.
PROFILE = ("adm_code", "student_name", "father_name", "mother_name", "catg",
           "address", "contact", "class", "sec")
REPORT_PROJECTION = {
    **dict.fromkeys(PROFILE, 1), "_id": 0,
    "fee_heads": 1, "total_fee": 1, "discount": 1, "previous_pending_fee": 1,
    "fee_payments": 1, "transport_stand": 1, "transport_charges": 1,
    "transport_assignments": 1, "transport_monthly_due": 1,
    "bus_number": 1, "bus_no": 1,
}


def _str(value):
    return "" if value is None else str(value).strip()


def _gender_group(value):
    """Count the admission gender field without guessing missing values."""
    value = _str(value).casefold()
    if value in ("male", "boy", "boys", "m"):
        return "boys"
    if value in ("female", "girl", "girls", "f"):
        return "girls"
    return "other"


def _natural(value):
    """Order numeric class/admission values naturally (2 before 10)."""
    return tuple((0, int(p)) if p.isdigit() else (1, p.casefold())
                 for p in re.split(r"(\d+)", _str(value)) if p)


def _class_key(value):
    # The common preschool names should precede classes 1–12.
    value = _str(value)
    preschool = {"pre nursery": 0, "pre-nursery": 0, "playgroup": 0,
                 "nursery": 1, "nur": 1, "lkg": 2, "kg": 2, "ukg": 3}
    key = value.casefold()
    if key in preschool:
        return (0, preschool[key], _natural(value))
    return (1, 0, _natural(value))


def _row_sort(s):
    return (_class_key(s.get("class")), _natural(s.get("sec")),
            _natural(s.get("student_name")), _natural(s.get("adm_code")))


def _money(value):
    return "—" if value is None else f"{value / 100:,.2f}"


def _default_month(year):
    now = datetime.now(IST)
    # When the configured session is in the future/past, show April initially.
    return MONTHS[(now.month - 4) % 12] if now.year - (now.month < 4) == int(year[:4]) else "April"


def _class_rows(students):
    """Annual gross fee by head, then net receivable/paid/balance from the live ledger.

    Fees are kept in integer paise until formatted. Do not treat an invalid snapshot
    as zero, because that would silently understate monetary totals.
    """
    names = {}
    rows = []
    for s in students:
        r = {k: _str(s.get(k)) for k in PROFILE}
        h = s.get("fee_heads")
        if isinstance(h, dict):
            for code, head in h.items():
                if isinstance(head, dict):
                    names.setdefault(code, _str(head.get("name")) or code.replace("_", " ").title())
        r.update(heads={}, discount=None, previous=None, annual=None, receivable=None,
                 paid=None, balance=None, issue=False)
        try:
            gross = gross_rows(s)
            pending = ledger(s)
            by_head = Counter()
            for amounts in gross.values():
                for code, amount in amounts.items():
                    by_head[code] += amount
            for code in by_head:
                names.setdefault(code, code.replace("_", " ").title())
            annual = cents(s["total_fee"])
            previous = cents(s.get("previous_pending_fee"))
            receivable = annual + previous
            balance = sum(sum(amounts.values()) for amounts in pending.values())
            paid = receivable - balance
            if paid < 0 or balance < 0:
                raise ValueError("Invalid fee balance")
            r.update(heads=dict(by_head), discount=cents(s.get("discount")),
                     previous=previous, annual=annual, receivable=receivable,
                     paid=paid, balance=balance)
        except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError):
            r["issue"] = True
        rows.append(r)

    preferred = ("admission_fee", "annual_fee", "exam_fee", "tuition_fee", "transport_fee")
    heads = sorted(names, key=lambda k: (preferred.index(k) if k in preferred else len(preferred), names[k].casefold(), k))
    head_columns = [(k, names[k]) for k in heads]
    valid = [r for r in rows if not r["issue"]]
    totals = {k: sum(r[k] for r in valid) for k in ("discount", "previous", "annual", "receivable", "paid", "balance")}
    totals["heads"] = {k: sum(r["heads"].get(k, 0) for r in valid) for k in heads}
    return rows, head_columns, totals, len(rows) - len(valid)


def _transport_rows(students, month):
    """Transport report uses the selected month's actual saved assignment/rate."""
    rows = []
    for s in students:
        r = {k: _str(s.get(k)) for k in ("adm_code", "student_name", "father_name", "class", "sec")}
        r.update(stand="", bus="", rate=None, due=None, annual=None, issue=False)
        try:
            head = s.get("fee_heads", {}).get("transport_fee", {})
            saved = s.get("transport_assignments")
            if saved:
                a = saved[month]
                stand, bus, rate = a.get("stand", ""), a.get("bus", ""), cents(a.get("rate"))
            else:
                stand = s.get("transport_stand", "NIL")
                bus = s.get("bus_no") or s.get("bus_number", "")
                rate = cents(head.get("amount", s.get("transport_charges", 0)))
            r.update(stand=_str(stand) or "NIL", bus=_str(bus), rate=rate)
            if head or saved or s.get("transport_monthly_due") is not None or rate:
                gross = gross_rows(s)
                if "transport_fee" not in gross[month] and rate:
                    raise ValueError("Transport rate has no configured fee head")
                amounts = [gross[m].get("transport_fee", 0) for m in MONTHS]
                r.update(due=gross[month].get("transport_fee", 0), annual=sum(amounts))
            else:
                r.update(due=0, annual=0)
        except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError):
            r["issue"] = True
        rows.append(r)

    valid = [r for r in rows if not r["issue"]]
    totals = {k: sum(r[k] for r in valid) for k in ("rate", "due", "annual")}
    users = sum(1 for r in rows if r["stand"].upper() not in ("", "NIL", "NONE", "NO"))
    return rows, totals, len(rows) - len(valid), users


@classrpt_bp.route("/", methods=["GET", "POST"])
def class_report():
    # Accounts report: Admin and individually authorised Clerk accounts.
    role=session.get("role")
    if not session.get("user") or role not in ("admin","clerk"):
        abort(403)
    if role=="clerk":
        from security_admin import require
        require("classrpt_bp")

    ctx = dict(year="", classes=[], sections=[], selected_class="", selected_sec="",
               class_sections={}, months=MONTHS, month="April", action="", counts=[],
               grand_total=0, boys_total=0, girls_total=0, other_total=0,
               rows=[], heads=[], totals={}, issues=0, transport_users=0,
               error="", status_message="", money=_money, COUNT=COUNT, CLASS=CLASS,
               TRANSPORT=TRANSPORT)
    status = 200
    try:
        key = scope()  # School, active academic session, and Active students.
        ctx["year"] = key["academic_session"]
        ctx["month"] = _default_month(ctx["year"])
        # A small, scoped roster projection supplies both dropdowns and the count.
        roster = list(col.find(key, {"_id": 0, "class": 1, "sec": 1, "gender": 1}))
        counts = Counter((_str(s.get("class")), _str(s.get("sec"))) for s in roster)
        combos = sorted(counts, key=lambda x: (_class_key(x[0]), _natural(x[1])))
        ctx["classes"] = sorted({c for c, _ in counts if c}, key=_class_key)
        ctx["sections"] = sorted({v for _, v in counts if v}, key=_natural)
        ctx["class_sections"] = {c: sorted({v for k, v in counts if k == c and v}, key=_natural)
                                 for c in ctx["classes"]}
        ctx["grand_total"] = len(roster)
        if not roster:
            ctx["status_message"] = "No active students found for this school and academic session."

        if request.method == "POST":
            action = request.form.get("action", "")
            if action not in ACTIONS:
                raise ValueError("Select a valid report.")
            ctx["action"] = action
            cls = request.form.get("class", "").strip()
            sec = request.form.get("sec", "").strip()
            month = request.form.get("month", ctx["month"])
            # Old form submissions remain supported, while the current form uses
            # an academic-session token to detect session changes.
            submitted_year = request.form.get("academic_session")
            if submitted_year and submitted_year != ctx["year"]:
                raise ValueError("Academic session changed. Please select the report again.")
            if action == COUNT:
                # School total intentionally ignores the class/section selection.
                gender_counts = Counter(
                    (_str(s.get("class")), _str(s.get("sec")), _gender_group(s.get("gender")))
                    for s in roster
                )
                ctx["counts"] = [
                    (c or "Not assigned", s or "Not assigned",
                     gender_counts[c, s, "boys"], gender_counts[c, s, "girls"],
                     gender_counts[c, s, "other"], counts[c, s])
                    for c, s in combos
                ]
                ctx["boys_total"] = sum(row[2] for row in ctx["counts"])
                ctx["girls_total"] = sum(row[3] for row in ctx["counts"])
                ctx["other_total"] = sum(row[4] for row in ctx["counts"])
            else:
                if cls and cls not in ctx["classes"]:
                    raise ValueError("Select a class from the active student roster.")
                allowed_sections = ctx["class_sections"].get(cls, ctx["sections"])
                if sec and sec not in allowed_sections:
                    raise ValueError("Select a section for the selected class.")
                ctx.update(selected_class=cls, selected_sec=sec)
                if month not in MONTHS:
                    raise ValueError("Select a valid transport month.")
                ctx["month"] = month
                # Use exact class/section values from the roster. Normalise only
                # for comparison/sorting, including legacy numeric class values.
                query = dict(key)
                if cls:
                    values = [s.get("class") for s in roster if _str(s.get("class")) == cls]
                    query["class"] = {"$in": list(dict.fromkeys(values))}
                if sec:
                    values = [s.get("sec") for s in roster if _str(s.get("sec")) == sec]
                    query["sec"] = {"$in": list(dict.fromkeys(values))}
                students = sorted(col.find(query, REPORT_PROJECTION), key=_row_sort)
                if not students:
                    ctx["status_message"] = "No students match the selected class and section."
                if action == CLASS:
                    ctx["rows"], ctx["heads"], ctx["totals"], ctx["issues"] = _class_rows(students)
                else:
                    ctx["rows"], ctx["totals"], ctx["issues"], ctx["transport_users"] = _transport_rows(students, month)
    except PyMongoError:
        current_app.logger.exception("Class report database read failed")
        ctx.update(error="Unable to read the school database. Check the connection and retry.", action="")
        status = 503
    except HTTPException as exc:
        if exc.code != 409:
            raise
        ctx.update(error="Configure exactly one active academic session in Management > Academic Session.", action="")
        status = 409
    except ValueError as exc:
        ctx.update(error=str(exc), action="")
        status = 400

    return render_template_string(PAGE, **ctx), status


PAGE = """
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Class Report</title>
<style>
*{box-sizing:border-box}body{font:14px Arial,sans-serif;background:#f4f6fa;color:#24354a;margin:0;padding:20px}
main{max-width:1500px;margin:auto}.panel{background:white;border:1px solid #dce5ef;border-radius:12px;padding:22px;margin-bottom:16px}
h1{font-size:24px;margin:0 0 8px;color:#174c85}h2{font-size:19px;margin:0 0 10px;color:#174c85}
.session{color:#55657a;margin:0 0 18px}.filters{display:grid;grid-template-columns:repeat(3,minmax(120px,1fr));gap:12px;max-width:850px}
label{font-weight:bold;display:block}select{display:block;width:100%;margin:6px 0 0;padding:10px;border:1px solid #b8c8da;border-radius:6px;background:white;color:#24354a}
.actions{display:flex;flex-wrap:wrap;gap:9px;margin-top:16px}button{background:#174c85;color:white;border:0;border-radius:6px;padding:11px 15px;font:inherit;font-weight:bold;cursor:pointer}
button:hover{background:#123b69}button.secondary{background:#087b72}button.print{background:#334155}
.info,.warning,.error{padding:12px;border-radius:6px;margin:12px 0}.info{background:#edf5ff;color:#174c85}.warning{background:#fff5df;color:#855400}.error{background:#fde9e8;color:#a21c25}
.summary{display:flex;flex-wrap:wrap;gap:12px;margin:12px 0}.metric{border:1px solid #dce5ef;border-radius:8px;padding:12px 20px;min-width:140px;background:#f8fbff}
.metric span{display:block;color:#55657a;font-size:12px;margin-bottom:5px}.metric strong{font-size:20px;color:#174c85}
.scroll{overflow:auto}table{border-collapse:collapse;width:100%;background:white}th,td{border:1px solid #dbe4ed;padding:8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}
th{background:#174c85;color:white;font-size:12px}tbody tr:nth-child(even){background:#f5f8fc}td.num,th.num{text-align:right;white-space:nowrap}tfoot td{background:#e4edf8;font-weight:bold}small{color:#53647a}.bad{color:#a21c25;font-weight:bold}
.count-table{max-width:760px}.heading{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
@media(max-width:640px){body{padding:10px}.panel{padding:14px}.filters{grid-template-columns:1fr}.actions button{width:100%}}
@page{size:A4 landscape;margin:8mm}
@media print{body{background:white;padding:0;font-size:9px;color:#111}.no-print{display:none!important}.panel{border:0;padding:0;margin:0}.scroll{overflow:visible}table{table-layout:fixed;font-size:8px}thead{display:table-header-group}tr{break-inside:avoid}th,td{padding:3px;white-space:normal!important;overflow-wrap:anywhere;color:#111}th{background:#e5e9ef}tfoot td{background:#eee}.metric{padding:5px 9px;min-width:90px}.metric strong{font-size:12px}.summary{gap:4px}.count-table{max-width:none}.heading h2{font-size:15px}}
</style>
</head>
<body>
<main>
<section class="panel no-print">
<h1>Class Report</h1>
<p class="session">Academic Session: <strong>{{ year or 'Not configured' }}</strong></p>
{% if error %}<p class="error" role="alert">{{ error }}</p>{% endif %}
{% if status_message %}<p class="info" role="status">{{ status_message }}</p>{% endif %}
{% if year %}
<form method="post" action="{{ url_for('classrpt_bp.class_report') }}">
<input type="hidden" name="academic_session" value="{{ year }}">
<div class="filters">
  <label>Class
    <select name="class" id="class-select"><option value="">All Classes</option>
    {% for c in classes %}<option value="{{ c }}" {% if c == selected_class %}selected{% endif %}>{{ c }}</option>{% endfor %}
    </select>
  </label>
  <label>Section
    <select name="sec" id="section-select"><option value="">All Sections</option>
    {% for s in sections %}<option value="{{ s }}" {% if s == selected_sec %}selected{% endif %}>{{ s }}</option>{% endfor %}
    </select>
  </label>
  <label>Transport Month
    <select name="month">{% for m in months %}<option {% if month == m %}selected{% endif %}>{{ m }}</option>{% endfor %}</select>
  </label>
</div>
<div class="actions">
  <button name="action" value="{{ CLASS }}">{{ CLASS }}</button>
  <button class="secondary" name="action" value="{{ COUNT }}">{{ COUNT }}</button>
  <button name="action" value="{{ TRANSPORT }}">{{ TRANSPORT }}</button>
</div>
<p><small>School total includes every active student in this session, regardless of class or section.</small></p>
</form>
{% endif %}
</section>
{% if action %}
<section class="panel">
<div class="heading"><div><h2>{{ action }}</h2>
<p class="session">Academic Session: {{ year }}{% if action != COUNT %} · {{ selected_class or 'All Classes' }} / {{ selected_sec or 'All Sections' }}{% endif %}{% if action == TRANSPORT %} · {{ month }}{% endif %}</p></div>
{% if session.get('role') != 'clerk' or module_allowed('classrpt_bp','print') %}<button class="print no-print" type="button" onclick="window.print()">Print Report</button>{% endif %}</div>
{% if action == COUNT %}
<div class="summary">
<div class="metric"><span>Total Students</span><strong>{{ grand_total }}</strong></div>
<div class="metric"><span>Total Boys</span><strong>{{ boys_total }}</strong></div>
<div class="metric"><span>Total Girls</span><strong>{{ girls_total }}</strong></div>
{% if other_total %}<div class="metric"><span>Other / Not Specified</span><strong>{{ other_total }}</strong></div>{% endif %}
</div>
<div class="scroll count-table"><table><thead><tr><th>Class</th><th>Section</th><th class="num">Boys</th><th class="num">Girls</th>{% if other_total %}<th class="num">Other / Not Specified</th>{% endif %}<th class="num">Student Count</th></tr></thead><tbody>
{% for c,s,b,g,o,n in counts %}<tr><td>{{ c }}</td><td>{{ s }}</td><td class="num">{{ b }}</td><td class="num">{{ g }}</td>{% if other_total %}<td class="num">{{ o }}</td>{% endif %}<td class="num">{{ n }}</td></tr>{% else %}<tr><td colspan="{{ 6 if other_total else 5 }}">No active students found.</td></tr>{% endfor %}
</tbody><tfoot><tr><td colspan="2">Grand Total</td><td class="num">{{ boys_total }}</td><td class="num">{{ girls_total }}</td>{% if other_total %}<td class="num">{{ other_total }}</td>{% endif %}<td class="num">{{ grand_total }}</td></tr></tfoot></table></div>
{% elif action == CLASS %}
<div class="summary">
<div class="metric"><span>Total Students</span><strong>{{ rows|length }}</strong></div>
<div class="metric"><span>{{ 'Valid rows: ' if issues else '' }}Total Receivable (₹)</span><strong>{{ money(totals.receivable) }}</strong></div>
<div class="metric"><span>{{ 'Valid rows: ' if issues else '' }}Paid Fee (₹)</span><strong>{{ money(totals.paid) }}</strong></div>
<div class="metric"><span>{{ 'Valid rows: ' if issues else '' }}Balance (₹)</span><strong>{{ money(totals.balance) }}</strong></div></div>
{% if issues %}<p class="warning">{{ issues }} student record(s) have an invalid or incomplete fee snapshot. Student details remain visible; fee figures and totals include only valid records. Review those admissions in Student Modify.</p>{% endif %}
<p><small>Fee-head amounts are gross annual charges before discount. Receivable = net annual fee + previous session dues. Paid fee excludes late charges and cancelled payments.</small></p>
<div class="scroll"><table><thead><tr>
<th>Adm Code</th><th>Name</th><th>Class</th><th>Section</th><th>Father</th><th>Mother</th><th>Category</th><th>Address</th><th>Contact</th>
{% for code,label in heads %}<th class="num">{{ label }} (₹)</th>{% endfor %}
<th class="num">Discount</th><th class="num">Net Annual Fee</th><th class="num">Previous Dues</th><th class="num">Receivable</th><th class="num">Paid</th><th class="num">Balance</th></tr></thead><tbody>
{% for r in rows %}<tr><td>{{ r.adm_code }}{% if r.issue %}<div class="bad">Review fees</div>{% endif %}</td><td>{{ r.student_name }}</td><td>{{ r['class'] }}</td><td>{{ r.sec }}</td><td>{{ r.father_name }}</td><td>{{ r.mother_name }}</td><td>{{ r.catg }}</td><td>{{ r.address }}</td><td>{{ r.contact }}</td>
{% for code,label in heads %}<td class="num">{{ money(none if r.issue else r.heads.get(code,0)) }}</td>{% endfor %}
{% for field in ['discount','annual','previous','receivable','paid','balance'] %}<td class="num">{{ money(r[field]) }}</td>{% endfor %}</tr>
{% else %}<tr><td colspan="{{ 15 + heads|length }}">No students match the selected filters.</td></tr>{% endfor %}
</tbody><tfoot><tr><td colspan="9">{{ 'Subtotal (valid records)' if issues else 'Grand Totals' }}</td>
{% for code,label in heads %}<td class="num">{{ money(totals.heads[code]) }}</td>{% endfor %}
{% for field in ['discount','annual','previous','receivable','paid','balance'] %}<td class="num">{{ money(totals[field]) }}</td>{% endfor %}</tr></tfoot></table></div>
{% elif action == TRANSPORT %}
<div class="summary"><div class="metric"><span>Total Students</span><strong>{{ rows|length }}</strong></div><div class="metric"><span>Students with Assigned Stand</span><strong>{{ transport_users }}</strong></div><div class="metric"><span>{{ 'Valid rows: ' if issues else '' }}{{ month }} Transport Due (₹)</span><strong>{{ money(totals.due) }}</strong></div><div class="metric"><span>{{ 'Valid rows: ' if issues else '' }}Annual Transport Fee (₹)</span><strong>{{ money(totals.annual) }}</strong></div></div>
{% if issues %}<p class="warning">{{ issues }} transport record(s) need review. Fee totals include only valid records.</p>{% endif %}
<p><small>Rate is the saved monthly transport rate; due reflects the selected month's configured percentage or scheduled transport change. Annual fee is before discount.</small></p>
<div class="scroll"><table><thead><tr><th>Adm Code</th><th>Name</th><th>Class</th><th>Section</th><th>Father</th><th>Transport Stand</th><th>Bus No.</th><th class="num">Monthly Rate (₹)</th><th class="num">{{ month }} Due (₹)</th><th class="num">Annual Transport (₹)</th></tr></thead><tbody>
{% for r in rows %}<tr><td>{{ r.adm_code }}{% if r.issue %}<div class="bad">Review transport</div>{% endif %}</td><td>{{ r.student_name }}</td><td>{{ r['class'] }}</td><td>{{ r.sec }}</td><td>{{ r.father_name }}</td><td>{{ r.stand or '—' }}</td><td>{{ r.bus }}</td><td class="num">{{ money(r.rate) }}</td><td class="num">{{ money(r.due) }}</td><td class="num">{{ money(r.annual) }}</td></tr>
{% else %}<tr><td colspan="10">No students match the selected filters.</td></tr>{% endfor %}
</tbody><tfoot><tr><td colspan="7">{{ 'Subtotal (valid records)' if issues else 'Grand Totals' }}</td><td class="num">{{ money(totals.rate) }}</td><td class="num">{{ money(totals.due) }}</td><td class="num">{{ money(totals.annual) }}</td></tr></tfoot></table></div>
{% endif %}
</section>
{% endif %}
</main>
{% if year %}
<script>
(function(){
  const classSel=document.getElementById('class-select'),sectionSel=document.getElementById('section-select');
  const mapping={{ class_sections|tojson }},allSections={{ sections|tojson }};
  if(!classSel || !sectionSel) return;
  function updateSections(){
    const old=sectionSel.value;
    const values=classSel.value ? (Object.prototype.hasOwnProperty.call(mapping,classSel.value) ? mapping[classSel.value] : []) : allSections;
    sectionSel.replaceChildren(new Option('All Sections',''));
    for(const value of values) sectionSel.add(new Option(value,value));
    if(values.includes(old)) sectionSel.value=old;
  }
  classSel.addEventListener('change',updateSections);
  updateSections();
})();
</script>
{% endif %}
</body></html>
"""
