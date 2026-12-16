import secrets
from datetime import datetime, timezone
from flask import Blueprint, session, request, abort, redirect, url_for, render_template_string
from pymongo.errors import PyMongoError
from db import school_collection
from fee_heads import MONTHS
from dynamic_structure import money, annual
from admission_policy import add_bus, bus_master_list

transport_settings_bp = Blueprint("transport_settings", __name__)

@transport_settings_bp.route("/", methods=["GET","POST"])
def index():
    if not session.get("user") or session.get("role") != "admin":
        abort(403)
    sid = session.get("school_id") or "SCHOOL001"
    token = session.setdefault("transport_settings_csrf", secrets.token_urlsafe(32))
    if request.method == "POST" and not secrets.compare_digest(token, request.form.get("csrf","")):
        abort(403)
    sessions, rows, sources, buses = [], [], [], []
    selected, error = "", ""
    editable, enabled = False, False
    perc = dict.fromkeys(MONTHS,0)
    try:
        if school_collection is None:
            raise RuntimeError()
        db = school_collection.database
        buses = bus_master_list(db,sid)
        sessions = list(db.academic_sessions.find({"school_id":sid,"start_year":{"$gte":2027}}).sort("start_year",1))
        selected = request.values.get("academic_session") or next((s["session_name"] for s in sessions if s["status"]=="Active"), sessions[0]["session_name"] if sessions else "")
        target = next((s for s in sessions if s["session_name"]==selected),None)
        if not target:
            raise ValueError("Create an academic session first.")
        editable = target["status"] in ("Upcoming", "Active")
        scope = {"school_id":sid,"academic_session":selected}
        heads = db.fee_heads
        heads.create_index([("school_id",1),("academic_session",1),("code",1)],unique=True)
        heads.create_index([("school_id",1),("academic_session",1),("name_key",1)],unique=True)
        hk = {**scope,"code":"transport_fee"}
        heads.update_one(hk,{"$setOnInsert":{**hk,"name":"Transport Fee","name_key":"transport fee","frequency":"Custom Months","month_percent":target["transport_month_percent"],"active":True,"system":True}},upsert=True)
        head = heads.find_one(hk)
        perc = head["month_percent"]
        enabled = head["active"]
        col = db.transport_fee_structures
        col.create_index([("school_id",1),("academic_session",1),("stand_key",1)],unique=True)
        sources = [s["session_name"] for s in sessions if 2027 <= s["start_year"] < target["start_year"]]
        if request.method=="POST":
            if not editable:
                abort(403)
            action = request.form.get("action")
            if action=="add_bus":
                add_bus(db,sid,request.form.get("bus_number",""))
            elif action=="schedule":
                values = {m:int(request.form.get(m,"")) for m in MONTHS}
                if any(not 0<=v<=100 for v in values.values()) or not sum(values.values()):
                    raise ValueError("Enter percentages 0 to 100 with at least one chargeable month.")
                heads.update_one(hk,{"$set":{"month_percent":values,"frequency":"Custom Months"}})
            elif action in ("add","edit","toggle"):
                from bson import ObjectId
                if action!="add":
                    rid = request.form.get("record_id","")
                    if not ObjectId.is_valid(rid):
                        raise ValueError("Invalid stand.")
                    key = {**scope,"_id":ObjectId(rid)}
                    old = col.find_one(key)
                    if not old:
                        raise ValueError("Stand not found.")
                if action=="toggle":
                    col.update_one(key,{"$set":{"active":not old["active"]}})
                else:
                    name = " ".join(request.form.get("stand","").split())
                    if not name or len(name)>100:
                        raise ValueError("Enter a stand name (maximum 100 characters).")
                    values = {"stand":name,"stand_key":name.casefold(),"charges":money(request.form.get("charges","")),"updated_at":datetime.now(timezone.utc)}
                    if action=="add":
                        col.insert_one({**scope,**values,"active":True})
                    else:
                        col.update_one(key,{"$set":values})
            elif action=="copy":
                source = request.form.get("source","")
                if source in sources:
                    incoming = col.find({"school_id":sid,"academic_session":source})
                else:
                    raise ValueError("Select a valid previous session.")
                prepared = []
                for r in incoming:
                    name = " ".join(str(r["stand"]).split())
                    if not name or len(name)>100:
                        raise ValueError("Source contains an invalid stand.")
                    prepared.append({"stand":name,"stand_key":name.casefold(),"charges":money(r["charges"]),"active":r.get("active",True)})
                for r in prepared:
                    col.update_one({**scope,"stand_key":r["stand_key"]},{"$setOnInsert":{**scope,**r,"updated_at":datetime.now(timezone.utc)}},upsert=True)
            else:
                abort(400)
            return redirect(url_for(".index",academic_session=selected,saved=1))
        rows = list(col.find(scope).sort("stand_key",1))
        for r in rows:
            r["annual"] = annual(money(r["charges"]),perc) if enabled and r["active"] else 0
    except (ValueError, KeyError, TypeError) as e:
        error = str(e)
    except (PyMongoError, RuntimeError):
        error = "Database operation failed. Check connection or duplicate stand/bus number."
    return render_template_string(TEMPLATE,sessions=sessions,selected=selected,rows=rows,sources=sources,buses=buses,editable=editable,enabled=enabled,perc=perc,months=MONTHS,units=sum(perc.values())/100 if enabled else 0,csrf=token,error=error,saved=request.args.get("saved")=="1")

TEMPLATE = """
<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{font:14px Arial;background:#f4f6fa;color:#24354a;padding:16px}main{max-width:1100px;margin:auto;background:white;padding:22px;border-radius:12px}input,select,button{padding:8px;border:1px solid #bbc6d5;border-radius:5px}button{background:#174c85;color:white;cursor:pointer}table{border-collapse:collapse;width:100%}td,th{padding:8px;border-bottom:1px solid #ddd;text-align:left}th{background:#eef3fa}.months{display:grid;grid-template-columns:repeat(auto-fit,minmax(90px,1fr));gap:8px}.months input{width:65px}.error{color:#b91c1c}.ok{color:#15803d}form{margin:12px 0}.scroll{overflow:auto}
</style></head><body><main><h1>Transport Fee Settings</h1><p>Session-wise planning from 2027-28 onward. Changes apply to master settings; existing student balances and receipts are unchanged. Use Student Transport Management to revise existing student assignments.</p>
<form method="get"><label>Academic Session <select name="academic_session" onchange="this.form.submit()">{% for s in sessions %}<option value="{{s.session_name}}" {% if s.session_name==selected %}selected{% endif %}>{{s.session_name}} ({{s.status}})</option>{% endfor %}</select></label></form>
{% if error %}<p class="error">{{error}}</p>{% elif saved %}<p class="ok">Transport settings saved successfully.</p>{% endif %}
<section style="padding:12px 16px;margin:16px 0;background:#f0f5fc;border:1px solid #dbe5f1;border-radius:8px">
<h2 style="font-size:18px;margin:4px 0 8px">Bus Number Master</h2>
<p>Bus numbers are available for student admissions across this school's academic sessions.</p>
{% if editable %}
<form method="post">
<input type="hidden" name="csrf" value="{{csrf}}">
<input type="hidden" name="academic_session" value="{{selected}}">
<input name="bus_number" placeholder="Bus number / vehicle number" maxlength="80" required>
<button name="action" value="add_bus">Add Bus Number</button>
</form>
{% endif %}
{% if buses %}<div class="scroll"><table><tr><th>Registered Bus Numbers ({{buses|length}})</th></tr>{% for bus in buses %}<tr><td>{{bus}}</td></tr>{% endfor %}</table></div>
{% else %}<p>No bus numbers registered.</p>{% endif %}
</section>
<p>Transport fee head: {{'Active' if enabled else 'Inactive'}}. <a href="{{url_for('fee_heads.index',academic_session=selected)}}">Fee Head Master</a></p>
<form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="academic_session" value="{{selected}}">
<div class="months">{% for m in months %}<label>{{m}}<br><input type="number" name="{{m}}" min="0" max="100" step="1" value="{{perc[m]}}" required {% if not editable %}readonly{% endif %}> %</label>{% endfor %}</div>
<p>Saved charge units: <strong>{{units}}</strong></p>{% if editable %}<button name="action" value="schedule">Save Month Settings</button>{% endif %}</form>
{% if editable %}
<form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="academic_session" value="{{selected}}"><input name="stand" placeholder="Stand / route name" maxlength="100" required> <input name="charges" type="number" min="0" max="100000000" step="0.01" required placeholder="Monthly charge"> <button name="action" value="add">Add Stand</button></form>
{% if sources %}<form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="academic_session" value="{{selected}}"><select name="source" required>{% for s in sources %}<option>{{s}}</option>{% endfor %}</select> <button name="action" value="copy">Copy Missing Stands</button> <small>Existing stands are not overwritten.</small></form>{% endif %}
{% else %}<p>Read-only session.</p>{% endif %}
<div class="scroll"><table><tr><th>Stand / Route</th><th>Monthly (₹)</th><th>Annual (₹)</th><th>Status</th><th>Action</th></tr>
{% for r in rows %}<tr><td>{% if editable %}<input form="edit-{{r._id}}" name="stand" value="{{r.stand}}" required maxlength="100">{% else %}{{r.stand}}{% endif %}</td><td>{% if editable %}<input form="edit-{{r._id}}" name="charges" type="number" min="0" max="100000000" step="0.01" value="{{r.charges}}" required>{% else %}{{r.charges}}{% endif %}</td><td>{{'%.2f'|format(r.annual)}}</td><td>{{'Active' if r.active else 'Inactive'}}</td><td>{% if editable %}<form id="edit-{{r._id}}" method="post" style="display:inline"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="academic_session" value="{{selected}}"><input type="hidden" name="record_id" value="{{r._id}}"><button name="action" value="edit">Update</button></form> <form method="post" style="display:inline"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="academic_session" value="{{selected}}"><input type="hidden" name="record_id" value="{{r._id}}"><button name="action" value="toggle">{{'Deactivate' if r.active else 'Activate'}}</button></form>{% else %}Locked{% endif %}</td></tr>{% endfor %}</table></div></main></body></html>
"""
