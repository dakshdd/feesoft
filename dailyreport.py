from flask import Blueprint, request, render_template_string, abort
from fee_entry import records, scope, YEAR, IST
from db import get_school
from datetime import datetime, date

dailyreport_bp = Blueprint("dailyreport_bp", __name__)
MODES = ("All", "Cash", "Online", "Cheque", "UPI")
def fmt(v):
    return f"{v/100:,.2f}"

@dailyreport_bp.route("/", methods=["GET","POST"])
def daily_report():
    sc = scope()
    shown = request.method == "POST"
    day = request.form.get("report_date", datetime.now(IST).date().isoformat())
    mode = request.form.get("mode", "All")
    try:
        date.fromisoformat(day)
    except ValueError:
        abort(400)
    if mode not in MODES:
        abort(400)
    rows = sorted((t for t in records() if t["date"].date().isoformat()==day and (mode=="All" or t["mode"]==mode)), key=lambda t:t["date"]) if shown else []
    heads = {}
    for t in rows:
        for k,n in t.get("labels",{}).items():
            heads.setdefault(k,n)
        for k in t["heads"]:
            heads.setdefault(k,k)
    active = [t for t in rows if not t.get("is_cancelled")]
    totals = {k:sum(t["heads"].get(k,0) for t in active) for k in heads}
    summary = {m:[sum(t["paid"] for t in active if t["mode"]==m),sum(t["late"] for t in active if t["mode"]==m)] for m in MODES[1:]}
    return render_template_string(TEMPLATE, school=get_school(sc["school_id"]) or {}, year=YEAR, day=day, mode=mode, modes=MODES, shown=shown, rows=rows, heads=heads, totals=totals, due=sum(t["due"] for t in active), paid=sum(t["paid"] for t in active), late=sum(t["late"] for t in active), summary=summary, fmt=fmt)

TEMPLATE = '<!doctype html><html><head><meta charset="utf-8"><title>Daily Report</title>\r\n<style>\r\nbody{font-family:Segoe UI;margin:0;background:#f5f7fb;color:#222}\r\n.container{max-width:98%;margin:15px auto;background:#fff;padding:15px;\r\nborder-radius:8px;box-shadow:0 2px 8px #ddd;overflow:auto}\r\n.school{text-align:center;border-bottom:1px solid #ddd;padding-bottom:8px}\r\n.school h1{margin:0;font-size:22px;color:#2c3e50}\r\n.school p{margin:2px;color:#666;font-size:12px}\r\nh2{font-size:18px;color:#2c3e50}\r\ninput{padding:7px;border:1px solid #ccc;border-radius:4px}\r\nbutton{padding:7px 12px;border:0;border-radius:4px;background:#1abc9c;\r\ncolor:white;cursor:pointer;margin:2px}\r\ntable{border-collapse:collapse;width:100%;margin-top:15px;\r\nfont-size:12px;white-space:nowrap}\r\nth,td{border:1px solid #ddd;padding:6px;text-align:center}\r\nth{background:#2c3e50;color:#fff}\r\ntr:nth-child(even){background:#fafafa}\r\n.total{font-weight:bold;background:#d8f5d8!important}\r\n.cancel{background:#ffd6d6!important;color:#900;font-weight:bold}\r\n.paid{font-weight:bold;color:#087a35}\r\n.status{font-weight:bold}\r\nselect{padding:7px}.details{white-space:normal;min-width:100px;overflow-wrap:anywhere}.bottom{text-align:center;margin:15px}.summary{white-space:normal;width:auto;margin-left:auto}.summary th{background:#2c3e50}\n@page{size:A4 landscape;margin:6mm}\n@media print{body{background:white}.container{max-width:none;margin:0;padding:0;box-shadow:none;overflow:visible}form,.bottom{display:none}table{font-size:8px;white-space:normal}th,td{padding:2px;overflow-wrap:anywhere}.details{min-width:0}thead{display:table-header-group}tr{break-inside:avoid}*{print-color-adjust:exact}}\n</style>\r\n</head><body><div class="container">\n<div class="school"><h1>{{school.get(\'school_name\') or school.get(\'name\',\'\')}}</h1><p>{{school.get(\'address\') or school.get(\'school_address\',\'\')}}</p><p>{{school.get(\'phone\') or school.get(\'school_phone\',\'\')}}</p></div>\n<h2>{{mode}} Daily Report (IST) — {{day}} | Session {{year}}</h2>\n<form method="post"><label>Date: <input type="date" name="report_date" value="{{day}}" required></label>{% for m in modes %}<button name="mode" value="{{m}}">{{\'Combined\' if m==\'All\' else m}}</button>{% endfor %}</form>\n{% if shown %}{% if rows %}\n<table><thead><tr>{% for n in [\'Receipt\',\'Time\',\'Adm No\',\'Student\',\'Class\',\'Sec\',\'Months\'] %}<th>{{n}}</th>{% endfor %}{% for n in heads.values() %}<th>{{n}}</th>{% endfor %}<th>Fee Total</th><th>Late Fee</th><th>Paid</th><th>Balance</th><th>Mode</th><th>Payment Details</th><th>Status</th></tr></thead><tbody>\n{% for t in rows %}<tr class="{{\'cancel\' if t.get(\'is_cancelled\') else \'\'}}"><td>{{t.receipt_no}}</td><td>{{t.date.strftime(\'%I:%M:%S %p\')}}</td><td>{{t.adm_code}}</td><td>{{t.student_name}}</td><td>{{t.class}}</td><td>{{t.section}}</td><td>{{t.months|join(\', \')|replace(\'Previous Pending\',\'Previous Session Dues\')}}</td>{% for k in heads %}<td>{{fmt(t.heads.get(k,0))}}</td>{% endfor %}<td>{{fmt(t.due)}}</td><td>{{fmt(t.late)}}</td><td class="paid">{{fmt(t.paid+t.late)}}</td><td>{{fmt(t.due-t.paid)}}</td><td>{{t.mode}}</td><td class="details">{% set p=t.get(\'payment_details\') or {} %}{% if t.mode==\'Cheque\' and p.get(\'cheque_number\') %}{{p.cheque_number}}, {{p.cheque_date}}, {{p.bank_name}}{% if p.get(\'branch_name\') %}, {{p.branch_name}}{% endif %}{% elif p.get(\'payment_reference\') %}{{p.payment_reference}}{% else %}—{% endif %}</td><td>{{\'CANCELLED\' if t.get(\'is_cancelled\') else \'ACTIVE\'}}</td></tr>{% endfor %}\n<tr class="total"><td colspan="7">NET TOTAL</td>{% for k in heads %}<td>{{fmt(totals[k])}}</td>{% endfor %}<td>{{fmt(due)}}</td><td>{{fmt(late)}}</td><td>{{fmt(paid+late)}}</td><td>{{fmt(due-paid)}}</td><td colspan="3">—</td></tr></tbody></table>\n<table class="summary"><tr><th>Payment Mode</th><th>Fee Paid</th><th>Late Fine</th><th>Received</th></tr>{% for m,v in summary.items() %}<tr><td>{{m}}</td><td>{{fmt(v[0])}}</td><td>{{fmt(v[1])}}</td><td>{{fmt(v[0]+v[1])}}</td></tr>{% endfor %}<tr class="total"><td>Grand Total</td><td>{{fmt(paid)}}</td><td>{{fmt(late)}}</td><td>{{fmt(paid+late)}}</td></tr></table>\n<div class="bottom"><button onclick="window.print()">Print Daily Report</button></div>\n{% else %}<h2>No transactions found for {{day}}</h2>{% endif %}{% endif %}</div></body></html>'
