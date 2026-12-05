from flask import Blueprint, request, render_template_string
from bson import ObjectId
from bson.errors import InvalidId

# ------------------ Blueprint Setup ------------------
transport_bp = Blueprint("transport_bp", __name__)

# ✅ MongoDB connection
from db import transport_collection as stand_collection
# ------------------ HTML Template ------------------
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <title>Transport Module</title>
    <style>
        body { font-family: "Segoe UI", sans-serif; background:#f4f6f9; margin:0; padding:0; }
        .container { width:60%; margin:40px auto; background:white; padding:30px; border-radius:8px; 
                     box-shadow:0 4px 10px rgba(0,0,0,0.1); }
        h2 { color:#2c3e50; margin-bottom:20px; }
        form { margin-bottom:30px; }
        label { display:inline-block; width:120px; font-weight:bold; }
        input { width:200px; padding:6px; border:1px solid #ccc; border-radius:4px; font-size:14px; }
        button { margin-top:15px; padding:8px 16px; background:#1abc9c; color:white; border:none; 
                 border-radius:4px; cursor:pointer; font-size:14px; }
        button:hover { background:#16a085; }
        table { width:100%; border-collapse:collapse; margin-top:20px; }
        th, td { padding:10px; text-align:left; border-bottom:1px solid #ddd; font-size:14px; }
        th { background:#34495e; color:white; }
        tr:hover { background:#f1f1f1; }
    </style>
</head>
<body>
    <div class="container">
        <h2>🚍 Transport Management</h2><p><a href="{{url_for('transport_bp.student_transport')}}">Student Transport (Start / Stop)</a></p>
        <form method="POST">
            <label>Stand Name:</label>
            <input type="text" name="stand" required><br><br>
            <label>Charges:</label>
            <input type="number" name="charges" required><br><br>
            <button type="submit">➕ Add Transport</button>
        </form>

        <h3>📋 All Transport Records</h3>
        <table>
            <tr><th>Stand</th><th>Charges</th><th>Action</th></tr>
            {% for rec in records %}
            <tr>
                <td><input form="edit-{{ rec._id }}" name="stand" value="{{ rec.stand }}" required></td>
                <td><input form="edit-{{ rec._id }}" name="charges" type="number" min="0" step="1" value="{{ rec.charges }}" required></td>
                <td><form id="edit-{{ rec._id }}" method="POST" style="margin:0">
                    <input type="hidden" name="record_id" value="{{ rec._id }}">
                    <button type="submit" style="margin:0">Update</button>
                </form></td>
            </tr>
            {% endfor %}
        </table>
    </div>
</body>
</html>
"""

# ------------------ Routes ------------------


@transport_bp.route("/", methods=["GET", "POST"])
def transport_home():
    if request.method == "POST":
        stand = request.form.get("stand", "").strip()
        try:
            charges = int(request.form.get("charges", ""))
            if not stand or charges < 0:
                raise ValueError()
        except (ValueError, TypeError):
            return "Enter a valid stand and non-negative whole-number charges", 400
        record_id = request.form.get("record_id")
        if record_id:
            try:
                result = stand_collection.update_one(
                    {"_id": ObjectId(record_id)},
                    {"$set": {"stand": stand, "charges": charges}})
            except InvalidId:
                return "Invalid transport record", 400
            if not result.matched_count:
                return "Transport record not found", 404
        else:
            stand_collection.insert_one({"stand": stand, "charges": charges})
        return redirect(url_for("transport_bp.transport_home"))

    records = list(stand_collection.find())
    return render_template_string(HTML_TEMPLATE, records=records)

# Effective-month transport changes; no receipt documents are modified.
from flask import session, redirect, url_for
from db import master_collection
from transport_schedule import MONTHS, amount, rates, change_rates, transport_total, transport_due
from datetime import datetime, timezone
import math

STUDENT_PAGE = '''<!doctype html><meta charset="utf-8"><title>Student Transport</title>
<style>body{font:16px Arial;max-width:850px;margin:30px auto;padding:15px}input,select,button{padding:8px;margin:6px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:8px}th{background:#edf3f8}</style>
<h2>Student Transport Management</h2><a href="{{url_for('transport_bp.transport_home')}}">Stand master</a>
<form method="get"><input name="adm_code" value="{{adm}}" required placeholder="Admission number"><button>Search</button></form>
{% if message %}<p>{{message}}</p>{% endif %}
{% if student %}<h3>{{student.student_name}} | {{student.adm_code}}</h3>
<form method="post"><input type="hidden" name="adm_code" value="{{adm}}"><input type="hidden" name="revision" value="{{student.get('transport_revision',0)}}">
<label>Action <select name="action"><option value="start">Start / restart</option><option value="stop">Stop</option><option value="change">Change stand / rate</option></select></label>
<label>Effective month <select name="month">{% for m in months %}<option>{{m}}</option>{% endfor %}</select></label>
<label>Stand <select name="stand"><option value="">Select stand</option>{% for r in stands %}<option value="{{r.stand}}">{{r.stand}} ({{r.charges}})</option>{% endfor %}</select></label>
<label>Bus <input name="bus_no" value="{{student.get('bus_no','')}}"></label><button>Save transport change</button></form>
<p>Changes apply from selected month through March, replacing any later planned rates. May half, June zero.</p>
<table><tr><th>Month</th><th>Monthly rate</th><th>Due</th></tr>{% for m in months %}<tr><td>{{m}}</td><td>{{rates[m]}}</td><td>{{dues[m]}}</td></tr>{% endfor %}<tr><th colspan="2">Transport total</th><th>{{total}}</th></tr></table>
<h3>Change history</h3>{% for h in student.get('transport_history',[]) %}<p>{{h.month}} | {{h.action}} | {{h.rate}} | {{h.stand}} | {{h.at}}</p>{% endfor %}{% endif %}'''

@transport_bp.route('/student', methods=['GET','POST'])
def student_transport():
    if session.get('role') != 'admin':
        return 'Admin access required', 403
    adm = request.values.get('adm_code','').strip().upper()
    student = master_collection.find_one({'adm_code':adm}) if adm else None
    if request.method == 'POST':
        if not student:
            return 'Student not found', 404
        month = request.form.get('month'); action = request.form.get('action')
        if month not in MONTHS or action not in ('start','stop','change'):
            return 'Invalid action or month', 400
        stand = request.form.get('stand','').strip(); bus = request.form.get('bus_no','').strip()
        rate = 0.0
        if action != 'stop':
            record = stand_collection.find_one({'stand':stand})
            if not record:
                return 'Select a valid stand', 400
            try:
                rate = float(record['charges'])
                if not math.isfinite(rate) or rate < 0: raise ValueError()
            except (ValueError, TypeError, KeyError):
                return 'Invalid stand charges', 400
        else:
            stand = bus = ''
        revision = student.get('transport_revision',0)
        if request.form.get('revision') != str(revision):
            return 'Student changed; reload and retry', 409
        new_rates = change_rates(student, month, rate)
        old_total = transport_total(student)
        new_total = transport_total({'transport_monthly_rates':new_rates})
        if 'total_fee' not in student:
            return 'Student total fee missing; verify admission first', 409
        total = round(max(0, amount(student['total_fee']) - old_total + new_total),2)
        query = {'_id':student['_id'], 'total_fee':student['total_fee']}
        query['transport_revision'] = revision if 'transport_revision' in student else {'$exists':False}
        event = {'month':month,'action':action,'rate':rate,'stand':stand,'bus_no':bus,'at':datetime.now(timezone.utc).isoformat(),'by':session.get('user',''),'previous_rates':rates(student)}
        result = master_collection.update_one(query, {'$set':{'transport_monthly_rates':new_rates,'transport_total':new_total,'total_fee':total,'balance_fee':round(max(0,total-amount(student.get('paid_fee'))),2)},'$inc':{'transport_revision':1},'$push':{'transport_history':event}})
        if not result.modified_count:
            return 'Student changed; reload and retry',409
        return redirect(url_for('transport_bp.student_transport',adm_code=adm))
    return render_template_string(STUDENT_PAGE, adm=adm, student=student, message='Student not found' if adm and not student else '', months=MONTHS, stands=list(stand_collection.find()), rates=rates(student or {}), dues={m:transport_due(student or {},m) for m in MONTHS},total=transport_total(student or {}))

# Read-only month-wise report using the existing transport schedule.
from flask import render_template, abort

def report_assignment(student, month):
    stand = student.get('transport_stand', '') or ''
    bus = student.get('bus_no', '') or ''
    for event in student.get('transport_history', []) or []:
        effective = event.get('month')
        if effective in MONTHS and MONTHS.index(effective) <= MONTHS.index(month):
            stand = event.get('stand', '') or ''
            bus = event.get('bus_no', '') or ''
    return str(stand), str(bus)

@transport_bp.route('/report')
def transport_report():
    if session.get('role') != 'admin':
        abort(403)
    month = request.args.get('month', datetime.now().strftime('%B'))
    if month not in MONTHS:
        abort(400)
    filters = {k: request.args.get(k, '').strip() for k in ('class','sec','stand','bus')}
    rows = []
    for student in master_collection.find({}, {'student_name':1,'adm_code':1,'class':1,'sec':1,'father_name':1,'contact':1,'transport_stand':1,'bus_no':1,'transport_history':1,'transport_monthly_rates':1,'transport_charges':1,'transport_total':1}):
        rate = rates(student)[month]
        if rate <= 0:
            continue
        stand, bus = report_assignment(student, month)
        row = {k: str(student.get(k,'') or '') for k in ('student_name','adm_code','class','sec','father_name','contact')}
        row.update(stand=stand,bus=bus,rate=rate,due=transport_due(student,month))
        rows.append(row)
    options = {k: sorted({r[k] for r in rows if r[k]}) for k in filters}
    rows = [r for r in rows if all(not v or r[k]==v for k,v in filters.items())]
    rows.sort(key=lambda r:(r['bus'],r['stand'],r['class'],r['sec'],r['student_name'].casefold()))
    return render_template('transport_report.html', rows=rows, months=MONTHS, month=month, filters=filters, options=options, total=round(sum(r['due'] for r in rows),2))
