from flask import Blueprint, request, render_template_string, abort, Response
from fee_entry import records, scope, YEAR, IST
from db import get_school
from datetime import datetime, date
from xml.etree import ElementTree as ET
from uuid import uuid5, NAMESPACE_URL
from collections import defaultdict

dailyreport_bp = Blueprint("dailyreport_bp", __name__)
MODES = ("All", "Cash", "Online", "Cheque", "UPI")
def fmt(v):
    return f"{v/100:,.2f}"


# Ledger names must match existing ledgers in the selected Tally company.
PAYMENT_LEDGERS = {"Cash": "Cash", "Online": "Online Collection", "Cheque": "Cheque Collection", "UPI": "UPI Collection"}
FEE_LEDGERS = {"previous_pending": "Previous Session Dues"}

def tally_xml(rows, day, sc):
    root = ET.Element("ENVELOPE")
    def node(parent, tag, value):
        child = ET.SubElement(parent, tag)
        child.text = str(value)
        return child
    header = ET.SubElement(root, "HEADER")
    node(header, "TALLYREQUEST", "Import Data")
    body = ET.SubElement(root, "BODY")
    imp = ET.SubElement(body, "IMPORTDATA")
    desc = ET.SubElement(imp, "REQUESTDESC")
    node(desc, "REPORTNAME", "Vouchers")
    data = ET.SubElement(imp, "REQUESTDATA")
    groups = defaultdict(lambda: defaultdict(int))
    for t in rows:
        if t.get("is_cancelled"):
            continue
        mode = t["mode"]
        if mode not in PAYMENT_LEDGERS:
            raise ValueError("Unsupported payment mode: " + str(mode))
        if sum(t["heads"].values()) != t["paid"] or min([t["paid"], t["late"], *t["heads"].values()]) < 0:
            raise ValueError("Receipt allocation mismatch: " + str(t["receipt_no"]))
        for k, amount in t["heads"].items():
            if amount:
                name = FEE_LEDGERS.get(k, t.get("labels", {}).get(k, k))
                groups[mode][name] += amount
        if t["late"]:
            groups[mode]["Late Fine"] += t["late"]
    for mode, credits in sorted(groups.items()):
        total = sum(credits.values())
        if not total:
            continue
        uid = str(uuid5(NAMESPACE_URL, f"sgn:{sc['school_id']}:{sc['academic_session']}:{day}:{mode}"))
        msg = ET.SubElement(data, "TALLYMESSAGE")
        v = ET.SubElement(msg, "VOUCHER", {"VCHTYPE":"Receipt", "ACTION":"Create", "REMOTEID":uid})
        node(v, "DATE", day.replace("-", ""))
        node(v, "GUID", uid)
        node(v, "VOUCHERTYPENAME", "Receipt")
        node(v, "VOUCHERNUMBER", f"SGN-{day.replace('-', '')}-{mode}")
        node(v, "REFERENCE", uid)
        node(v, "NARRATION", f"School fee collection {day} | {mode} | {sc['academic_session']}")
        node(v, "PERSISTEDVIEW", "Accounting Voucher View")
        node(v, "ISINVOICE", "No")
        for name, amount in [(PAYMENT_LEDGERS[mode], -total), *sorted(credits.items())]:
            entry = ET.SubElement(v, "ALLLEDGERENTRIES.LIST")
            node(entry, "LEDGERNAME", name)
            node(entry, "ISDEEMEDPOSITIVE", "Yes" if amount < 0 else "No")
            node(entry, "AMOUNT", f"{amount // 100}.{amount % 100:02d}" if amount >= 0 else f"-{abs(amount)//100}.{abs(amount)%100:02d}")
    if not len(data):
        raise ValueError("No active collection to export")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)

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
    if shown and request.form.get("export") == "tally":
        try:
            payload = tally_xml(active, day, sc)
        except ValueError as exc:
            abort(400, description=str(exc))
        return Response(payload, mimetype="application/xml", headers={"Content-Disposition": f'attachment; filename="Tally_Collection_{day}_{mode}.xml"', "Cache-Control":"no-store"})
    totals = {k:sum(t["heads"].get(k,0) for t in active) for k in heads}
    summary = {m:[sum(t["paid"] for t in active if t["mode"]==m),sum(t["late"] for t in active if t["mode"]==m)] for m in MODES[1:]}
    return render_template_string(TEMPLATE, school=get_school(sc["school_id"]) or {}, year=YEAR, day=day, mode=mode, modes=MODES, shown=shown, rows=rows, heads=heads, totals=totals, due=sum(t["due"] for t in active), paid=sum(t["paid"] for t in active), late=sum(t["late"] for t in active), summary=summary, fmt=fmt)

TEMPLATE = '<!doctype html><html><head><meta charset="utf-8"><title>Daily Report</title>\r\n<style>\r\nbody{font-family:Segoe UI;margin:0;background:#f5f7fb;color:#222}\r\n.container{max-width:98%;margin:15px auto;background:#fff;padding:15px;\r\nborder-radius:8px;box-shadow:0 2px 8px #ddd;overflow:auto}\r\n.school{text-align:center;border-bottom:1px solid #ddd;padding-bottom:8px}\r\n.school h1{margin:0;font-size:22px;color:#2c3e50}\r\n.school p{margin:2px;color:#666;font-size:12px}\r\nh2{font-size:18px;color:#2c3e50}\r\ninput{padding:7px;border:1px solid #ccc;border-radius:4px}\r\nbutton{padding:7px 12px;border:0;border-radius:4px;background:#1abc9c;\r\ncolor:white;cursor:pointer;margin:2px}\r\ntable{border-collapse:collapse;width:100%;margin-top:15px;\r\nfont-size:12px;white-space:nowrap}\r\nth,td{border:1px solid #ddd;padding:6px;text-align:center}\r\nth{background:#2c3e50;color:#fff}\r\ntr:nth-child(even){background:#fafafa}\r\n.total{font-weight:bold;background:#d8f5d8!important}\r\n.cancel{background:#ffd6d6!important;color:#900;font-weight:bold}\r\n.paid{font-weight:bold;color:#087a35}\r\n.status{font-weight:bold}\r\nselect{padding:7px}.details{white-space:normal;min-width:100px;overflow-wrap:anywhere}.bottom{text-align:center;margin:15px}.summary{white-space:normal;width:auto;margin-left:auto}.summary th{background:#2c3e50}\n@page{size:A4 landscape;margin:6mm}\n@media print{body{background:white}.container{max-width:none;margin:0;padding:0;box-shadow:none;overflow:visible}form,.bottom{display:none}table{font-size:8px;white-space:normal}th,td{padding:2px;overflow-wrap:anywhere}.details{min-width:0}thead{display:table-header-group}tr{break-inside:avoid}*{print-color-adjust:exact}}\n</style>\r\n</head><body><div class="container">\n<div class="school"><h1>{{school.get(\'school_name\') or school.get(\'name\',\'\')}}</h1><p>{{school.get(\'address\') or school.get(\'school_address\',\'\')}}</p><p>{{school.get(\'phone\') or school.get(\'school_phone\',\'\')}}</p></div>\n<h2>{{mode}} Daily Report (IST) — {{day}} | Session {{year}}</h2>\n<form method="post"><label>Date: <input type="date" name="report_date" value="{{day}}" required></label>{% for m in modes %}<button name="mode" value="{{m}}">{{\'Combined\' if m==\'All\' else m}}</button>{% endfor %}</form>\n{% if shown %}{% if rows %}\n<table><thead><tr>{% for n in [\'Receipt\',\'Time\',\'Adm No\',\'Student\',\'Class\',\'Sec\',\'Months\'] %}<th>{{n}}</th>{% endfor %}{% for n in heads.values() %}<th>{{n}}</th>{% endfor %}<th>Fee Total</th><th>Late Fee</th><th>Paid</th><th>Balance</th><th>Mode</th><th>Payment Details</th><th>Status</th></tr></thead><tbody>\n{% for t in rows %}<tr class="{{\'cancel\' if t.get(\'is_cancelled\') else \'\'}}"><td>{{t.receipt_no}}</td><td>{{t.date.strftime(\'%I:%M:%S %p\')}}</td><td>{{t.adm_code}}</td><td>{{t.student_name}}</td><td>{{t.class}}</td><td>{{t.section}}</td><td>{{t.months|join(\', \')|replace(\'Previous Pending\',\'Previous Session Dues\')}}</td>{% for k in heads %}<td>{{fmt(t.heads.get(k,0))}}</td>{% endfor %}<td>{{fmt(t.due)}}</td><td>{{fmt(t.late)}}</td><td class="paid">{{fmt(t.paid+t.late)}}</td><td>{{fmt(t.due-t.paid)}}</td><td>{{t.mode}}</td><td class="details">{% set p=t.get(\'payment_details\') or {} %}{% if t.mode==\'Cheque\' and p.get(\'cheque_number\') %}{{p.cheque_number}}, {{p.cheque_date}}, {{p.bank_name}}{% if p.get(\'branch_name\') %}, {{p.branch_name}}{% endif %}{% elif p.get(\'payment_reference\') %}{{p.payment_reference}}{% else %}—{% endif %}</td><td>{{\'CANCELLED\' if t.get(\'is_cancelled\') else \'ACTIVE\'}}</td></tr>{% endfor %}\n<tr class="total"><td colspan="7">NET TOTAL</td>{% for k in heads %}<td>{{fmt(totals[k])}}</td>{% endfor %}<td>{{fmt(due)}}</td><td>{{fmt(late)}}</td><td>{{fmt(paid+late)}}</td><td>{{fmt(due-paid)}}</td><td colspan="3">—</td></tr></tbody></table>\n<table class="summary"><tr><th>Payment Mode</th><th>Fee Paid</th><th>Late Fine</th><th>Received</th></tr>{% for m,v in summary.items() %}<tr><td>{{m}}</td><td>{{fmt(v[0])}}</td><td>{{fmt(v[1])}}</td><td>{{fmt(v[0]+v[1])}}</td></tr>{% endfor %}<tr class="total"><td>Grand Total</td><td>{{fmt(paid)}}</td><td>{{fmt(late)}}</td><td>{{fmt(paid+late)}}</td></tr></table>\n<div class="bottom">{% if module_allowed(\'dailyreport_bp\',\'print\') %}<button onclick="window.print()">Print Daily Report</button><form method="post" style="display:inline"><input type="hidden" name="report_date" value="{{day}}"><input type="hidden" name="mode" value="{{mode}}"><button name="export" value="tally">Export Tally XML</button></form>{% endif %}</div>\n{% else %}<h2>No transactions found for {{day}}</h2>{% endif %}{% endif %}</div></body></html>'
