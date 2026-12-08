import secrets
import re
from datetime import datetime, timezone
from flask import Blueprint, session, request, abort, render_template_string, redirect, url_for
from pymongo.errors import PyMongoError
from db import school_collection
from academic_sessions import ensure_active_session

fee_heads_bp = Blueprint("fee_heads", __name__)
MONTHS = "April May June July August September October November December January February March".split()
FREQUENCIES = ["Monthly", "Quarterly", "Half Yearly", "Yearly", "One Time", "Custom Months"]
DEFAULTS = [
 ("admission_fee","Admission Fee","One Time"), ("annual_fee","Annual Fee","Yearly"),
 ("tuition_fee","Tuition Fee","Monthly"), ("transport_fee","Transport Fee","Custom Months"),
 ("devl_fee","Development Fee","Monthly"), ("eclass","E-Class Fee","Monthly"),
 ("science","Science Fee","Monthly"), ("computer","Computer Fee","Monthly"),
 ("kgarten","Kindergarten Fee","Monthly")]
def schedule(freq):
    indices = {"Monthly":range(12),"Quarterly":[0,3,6,9],"Half Yearly":[0,6],"Yearly":[0],"One Time":[0],"Custom Months":[]}[freq]
    return {m:100 if i in indices else 0 for i,m in enumerate(MONTHS)}

@fee_heads_bp.route("/", methods=["GET","POST"])
def index():
    if not session.get("user") or session.get("role") != "admin":
        abort(403)
    sid = session.get("school_id") or "SCHOOL001"
    token = session.setdefault("fee_head_csrf", secrets.token_urlsafe(32))
    if request.method == "POST" and not secrets.compare_digest(token, request.form.get("csrf","")):
        abort(403)
    error = ""
    rows, sessions = [], []
    selected = ""
    editable = False
    try:
        if school_collection is None:
            raise RuntimeError("Database unavailable")
        db = school_collection.database
        current = ensure_active_session(db, sid)
        sessions = list(db["academic_sessions"].find({"school_id":sid,"start_year":{"$gte":2027}}).sort("start_year",1))
        selected = request.values.get("academic_session") or current["session_name"]
        target = next((s for s in sessions if s["session_name"]==selected), None)
        if not target:
            selected = ""
            raise ValueError("Create or select an academic session first.")
        editable = target["status"] in ("Active", "Upcoming")
        col = db["fee_heads"]
        col.create_index([("school_id",1),("academic_session",1),("code",1)],unique=True)
        col.create_index([("school_id",1),("academic_session",1),("name_key",1)],unique=True)
        scope = {"school_id":sid,"academic_session":selected}
        for code,name,freq in DEFAULTS:
            perc = target["transport_month_percent"] if code=="transport_fee" else schedule(freq)
            col.update_one({**scope,"code":code},{"$setOnInsert":{**scope,"code":code,"name":name,"name_key":name.casefold(),"frequency":freq,"month_percent":perc,"active":True,"system":True}},upsert=True)
        if request.method=="POST":
            if not editable:
                abort(403)
            action = request.form.get("action")
            code = request.form.get("code","").strip()
            if action=="toggle":
                old = col.find_one({**scope,"code":code})
                if not old:
                    raise ValueError("Fee head not found.")
                col.update_one({**scope,"code":code},{"$set":{"active":not old["active"]}})
            elif action in ("create","edit"):
                name = " ".join(request.form.get("name","").split())
                freq = request.form.get("frequency","")
                if not name or len(name)>80 or freq not in FREQUENCIES:
                    raise ValueError("Enter a valid name and frequency.")
                perc = {m:int(request.form.get(m,"0")) for m in MONTHS}
                if any(not 0<=v<=100 for v in perc.values()) or not sum(perc.values()):
                    raise ValueError("Enter percentages from 0 to 100, with at least one chargeable month.")
                if freq!="Custom Months" and perc!=schedule(freq):
                    raise ValueError("Select Custom Months to change the standard schedule.")
                if action=="create":
                    code = re.sub(r"[^a-z0-9]+","_",name.lower()).strip("_")
                    if not code or col.find_one({**scope,"$or":[{"code":code},{"name_key":name.casefold()}]}):
                        raise ValueError("Fee head already exists or name is invalid.")
                    col.insert_one({**scope,"code":code,"name":name,"name_key":name.casefold(),"frequency":freq,"month_percent":perc,"active":True,"system":False,"created_at":datetime.now(timezone.utc)})
                else:
                    old=col.find_one({**scope,"code":code})
                    if not old:
                        raise ValueError("Fee head not found.")
                    if col.find_one({**scope,"name_key":name.casefold(),"code":{"$ne":code}}):
                        raise ValueError("Fee head name already exists.")
                    col.update_one({**scope,"code":code},{"$set":{"name":name,"name_key":name.casefold(),"frequency":freq,"month_percent":perc}})
            else:
                abort(400)
            return redirect(url_for(".index",academic_session=selected,saved=1))
        rows=list(col.find(scope).sort("code",1))
    except ValueError as e:
        error=str(e)
    except (PyMongoError,RuntimeError):
        error="Database operation failed. Check connection or duplicate fee head."
    if selected and not rows and school_collection is not None:
        try:
            rows=list(school_collection.database["fee_heads"].find({"school_id":sid,"academic_session":selected}).sort("code",1))
        except PyMongoError:
            pass
    return render_template_string(TEMPLATE,rows=rows,sessions=sessions,selected=selected,editable=editable,error=error,csrf=token,months=MONTHS,frequencies=FREQUENCIES,saved=request.args.get("saved")=="1")

TEMPLATE = """
<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{font:14px Arial;background:#f4f6fa;color:#24354a;padding:16px}main{max-width:1100px;margin:auto;background:white;padding:22px;border-radius:12px}input,select,button{padding:8px;border:1px solid #bbc6d5;border-radius:5px}button{background:#174c85;color:white;cursor:pointer}table{border-collapse:collapse;width:100%;margin-top:18px}td,th{padding:8px;border-bottom:1px solid #ddd;text-align:left}th{background:#eef3fa}.scroll{overflow:auto}.months{display:grid;grid-template-columns:repeat(auto-fit,minmax(95px,1fr));gap:8px;margin:12px 0}.months input{width:65px}.error{color:#b91c1c}.ok{color:#15803d}form{margin:8px 0}
</style></head><body><main><h1>Fee Head Master</h1><p>Planning only. Existing fee amounts and receipts are unchanged. All fee heads in active and upcoming sessions can be edited or deactivated. Transport changes are planning only.</p>
<form method="get"><label>Academic Session <select name="academic_session" onchange="this.form.submit()">{% for s in sessions %}<option value="{{s.session_name}}" {% if s.session_name==selected %}selected{% endif %}>{{s.session_name}} ({{s.status}})</option>{% endfor %}</select></label></form>
{% if error %}<p class="error">{{error}}</p>{% elif saved %}<p class="ok">Fee head saved successfully.</p>{% endif %}
{% if editable %}
<form method="post" id="editor"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="academic_session" value="{{selected}}"><input type="hidden" name="code" id="code"><input type="hidden" name="action" id="action" value="create">
<label>Fee Head Name <input name="name" id="name" maxlength="80" required></label>
<label>Frequency <select name="frequency" id="frequency">{% for f in frequencies %}<option>{{f}}</option>{% endfor %}</select></label>
<div class="months">{% for m in months %}<label>{{m}}<br><input type="number" name="{{m}}" min="0" max="100" value="100" required> %</label>{% endfor %}</div>
<button>Save Fee Head</button> <button type="button" onclick="resetEditor()">New / Reset</button></form>
{% else %}<p>Archived sessions are read-only.</p>{% endif %}
<div class="scroll"><table><thead><tr><th>Code</th><th>Name</th><th>Frequency</th><th>Charge units</th><th>Status</th><th>Action</th></tr></thead><tbody>
{% for r in rows %}<tr><td>{{r.code}}</td><td>{{r.name}}</td><td>{{r.frequency}}</td><td>{{r.month_percent.values()|sum / 100}}</td><td>{{"Active" if r.active else "Inactive"}}</td><td>
{% if editable %}<button type="button" data-head='{{ {"code":r.code,"name":r.name,"frequency":r.frequency,"month_percent":r.month_percent}|tojson }}' onclick="editHead(this)">Edit</button>
<form method="post" style="display:inline" onsubmit="return confirm('Change fee head status?')"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="academic_session" value="{{selected}}"><input type="hidden" name="code" value="{{r.code}}"><button name="action" value="toggle">{{"Deactivate" if r.active else "Activate"}}</button></form>{% else %}Locked{% endif %}</td></tr>{% endfor %}
</tbody></table></div></main>
<script>
const months={{months|tojson}}, editor=document.getElementById('editor');
function preset(){const f=editor.elements.frequency.value;const ix={"Monthly":[0,1,2,3,4,5,6,7,8,9,10,11],"Quarterly":[0,3,6,9],"Half Yearly":[0,6],"Yearly":[0],"One Time":[0]};if(f!=="Custom Months")months.forEach((m,i)=>editor.elements[m].value=ix[f].includes(i)?100:0);}
function resetEditor(){editor.reset();editor.elements.code.value="";editor.elements.action.value="create";preset();}
function editHead(b){const h=JSON.parse(b.dataset.head);editor.elements.code.value=h.code;editor.elements.action.value="edit";editor.elements.name.value=h.name;editor.elements.frequency.value=h.frequency;months.forEach(m=>editor.elements[m].value=h.month_percent[m]);editor.scrollIntoView();}
if(editor)editor.elements.frequency.onchange=preset;
</script></body></html>
"""
