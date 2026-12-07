
import json, secrets, re
from pathlib import Path
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime, timezone
from flask import Blueprint, session, request, abort, redirect, url_for, render_template_string
from pymongo.errors import PyMongoError
from db import school_collection
from fee_heads import DEFAULTS, schedule

dynamic_structure_bp = Blueprint("dynamic_structure", __name__)
LEGACY = {"admission_fee":"admission","annual_fee":"annual","tuition_fee":"tuition"}

def money(value):
    try:
        n = Decimal(str(value))
        if not n.is_finite() or not 0 <= n <= 100000000:
            raise ValueError()
        return float(n.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Enter valid non-negative fee amounts (maximum 10 crore).")

def annual(amount, perc):
    return sum(int((Decimal(str(amount))*Decimal(str(v))).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) for v in perc.values()) / 100

@dynamic_structure_bp.route("/", methods=["GET","POST"])
def index():
    if not session.get("user") or session.get("role") != "admin":
        abort(403)
    sid = session.get("school_id") or "SCHOOL001"
    token = session.setdefault("structure_csrf", secrets.token_urlsafe(32))
    if request.method == "POST" and not secrets.compare_digest(token, request.form.get("csrf","")):
        abort(403)
    sessions, classes, rows, sources = [], [], [], []
    selected = cls = error = ""
    editable = False
    total = 0
    saved = False
    try:
        legacy = json.loads(Path(__file__).with_name("fee_data.json").read_text(encoding="utf-8"))
        if school_collection is None:
            raise RuntimeError()
        db = school_collection.database
        sessions = list(db.academic_sessions.find({"school_id":sid}).sort("start_year",1))
        selected = request.values.get("academic_session") or next((s["session_name"] for s in sessions if s["status"]=="Upcoming"), sessions[0]["session_name"] if sessions else "")
        target = next((s for s in sessions if s["session_name"]==selected),None)
        if not target:
            raise ValueError("Create or select an academic session first.")
        editable = target["status"]=="Upcoming"
        scope = {"school_id":sid,"academic_session":selected}
        col = db.fee_structures
        col.create_index([("school_id",1),("academic_session",1),("class_key",1)],unique=True)
        heads = db.fee_heads
        heads.create_index([("school_id",1),("academic_session",1),("code",1)],unique=True)
        heads.create_index([("school_id",1),("academic_session",1),("name_key",1)],unique=True)
        for code,name,freq in DEFAULTS:
            perc = target["transport_month_percent"] if code=="transport_fee" else schedule(freq)
            heads.update_one({**scope,"code":code},{"$setOnInsert":{**scope,"code":code,"name":name,"name_key":name.casefold(),"frequency":freq,"month_percent":perc,"active":True,"system":True}},upsert=True)
        active = list(heads.find({**scope,"active":True,"code":{"$ne":"transport_fee"}}).sort("code",1))
        docs = list(col.find(scope))
        classes = list(legacy)
        for d in docs:
            if d["class_key"] not in {c.casefold() for c in classes}:
                classes.append(d["class_name"])
        cls = request.values.get("class") or (classes[0] if classes else "")
        if cls not in classes:
            if request.method == "POST":
                raise ValueError("Select a valid class.")
            cls = classes[0] if classes else ""
        key = {**scope,"class_key":cls.casefold()}
        doc = col.find_one(key) or {}
        amounts = doc.get("amounts",{})
        if target["status"]=="Active":
            active = [h for h in active if h["code"] in LEGACY]
        if not editable:
            amounts = {k:legacy.get(cls,{}).get(v,0) for k,v in LEGACY.items()} if target["status"]=="Active" else amounts
        sources = list(col.find({"school_id":sid},{"academic_session":1,"class_name":1,"class_key":1}).sort("academic_session",1))
        if request.method=="POST":
            if not editable:
                abort(403)
            action = request.form.get("action")
            if action=="add":
                name = " ".join(request.form.get("new_class","").split())
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,39}",name):
                    raise ValueError("Enter a valid class name.")
                if name.casefold() in {c.casefold() for c in classes}:
                    raise ValueError("Class already exists.")
                col.insert_one({**scope,"class_key":name.casefold(),"class_name":name,"amounts":{},"updated_at":datetime.now(timezone.utc)})
                return redirect(url_for(".index",academic_session=selected,**{"class":name}))
            if action=="save":
                values = dict(amounts)
                for h in active:
                    values[h["code"]] = money(request.form.get("amount_"+h["code"],""))
                col.update_one(key,{"$set":{"class_name":cls,"amounts":values,"updated_at":datetime.now(timezone.utc)}},upsert=True)
                return redirect(url_for(".index",academic_session=selected,saved=1,**{"class":cls}))
            if action=="copy":
                source = request.form.get("source","")
                if source=="legacy":
                    incoming = {k:legacy.get(cls,{}).get(v,0) for k,v in LEGACY.items()}
                else:
                    from bson import ObjectId
                    if not ObjectId.is_valid(source):
                        raise ValueError("Select a valid source.")
                    old = col.find_one({"school_id":sid,"_id":ObjectId(source)})
                    if not old:
                        raise ValueError("Source not found.")
                    incoming = old.get("amounts",{})
                amounts = {h["code"]:money(incoming.get(h["code"],0)) for h in active}
            else:
                abort(400)
        for h in active:
            a = money(amounts.get(h["code"],0))
            y = annual(a,h["month_percent"])
            rows.append(dict(code=h["code"],name=h["name"],frequency=h["frequency"],units=sum(h["month_percent"].values())/100,amount=a,annual=y,percent=list(h["month_percent"].values())))
        total = sum(r["annual"] for r in rows)
        saved = request.args.get("saved")=="1"
    except (ValueError, InvalidOperation) as e:
        error = str(e)
    except (PyMongoError, RuntimeError, OSError, KeyError, TypeError):
        error = "Unable to load or save fee structure. Check database and configuration."
    return render_template_string(TEMPLATE,sessions=sessions,classes=classes,selected=selected,cls=cls,rows=rows,total=total,editable=editable,csrf=token,error=error,saved=saved,sources=sources)

TEMPLATE = """
<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{font:14px Arial;background:#f4f6fa;color:#24354a;padding:16px}main{max-width:1100px;margin:auto;background:white;padding:22px;border-radius:12px}input,select,button{padding:8px;border:1px solid #bbc6d5;border-radius:5px}button{background:#174c85;color:white;cursor:pointer}table{border-collapse:collapse;width:100%;margin-top:18px}td,th{padding:8px;border-bottom:1px solid #ddd;text-align:left}th{background:#eef3fa}.scroll{overflow:auto}.error{color:#b91c1c}.ok{color:#15803d}form{margin:12px 0}input[type=number]{width:110px}
</style></head><body><main><h1>Dynamic Fee Structure</h1><p>Planning only. Transport is route-wise and excluded. Existing student fees and receipts are unchanged.</p>
{% if error %}<p class="error">{{error}}</p>{% elif saved %}<p class="ok">Fee structure saved successfully.</p>{% endif %}
<form method="get"><label>Academic Session <select name="academic_session" onchange="this.form.submit()">{% for s in sessions %}<option value="{{s.session_name}}" {% if s.session_name==selected %}selected{% endif %}>{{s.session_name}} ({{s.status}})</option>{% endfor %}</select></label> <label>Class <select name="class" onchange="this.form.submit()">{% for c in classes %}<option {% if c==cls %}selected{% endif %}>{{c}}</option>{% endfor %}</select></label></form>
{% if editable %}
<form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="academic_session" value="{{selected}}"><input type="hidden" name="class" value="{{cls}}"><input name="new_class" required maxlength="40" placeholder="New class name"> <button name="action" value="add">Add Class</button></form>
<form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="academic_session" value="{{selected}}"><input type="hidden" name="class" value="{{cls}}"><select name="source"><option value="legacy">Existing JSON fees for this class</option>{% for s in sources %}<option value="{{s._id}}">{{s.academic_session}} / {{s.class_name}}</option>{% endfor %}</select> <button name="action" value="copy">Load Copy</button> <small>Review and Save to apply.</small></form>
{% else %}<p>Read-only. Current session shows legacy class fee amounts only.</p>{% endif %}
<form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="academic_session" value="{{selected}}"><input type="hidden" name="class" value="{{cls}}">
<div class="scroll"><table><thead><tr><th>Fee Head</th><th>Frequency</th><th>Amount per charge (₹)</th><th>Units</th><th>Annual (₹)</th></tr></thead><tbody>
{% for r in rows %}<tr><td>{{r.name}}</td><td>{{r.frequency}}</td><td><input type="number" name="amount_{{r.code}}" value="{{r.amount}}" min="0" max="100000000" step="0.01" required {% if not editable %}readonly{% endif %} data-percent='{{r.percent|tojson}}' oninput="calc()"></td><td>{{r.units}}</td><td class="annual">{{'%.2f'|format(r.annual)}}</td></tr>{% endfor %}
</tbody></table></div><h2>Total Annual Fee: ₹ <span id="total">{{'%.2f'|format(total)}}</span></h2>{% if editable and cls and rows %}<button name="action" value="save">Save Fee Structure</button>{% endif %}</form></main>
<script>function calc(){let total=0;document.querySelectorAll('input[data-percent]').forEach(i=>{let cents=Math.round((Number(i.value)||0)*100);let n=JSON.parse(i.dataset.percent).reduce((s,p)=>s+Math.round(cents*p/100),0);i.closest('tr').querySelector('.annual').textContent=(n/100).toFixed(2);total+=n;});document.getElementById('total').textContent=(total/100).toFixed(2);}</script></body></html>
"""
