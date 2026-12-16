
import secrets
import json
import re
from pathlib import Path
from datetime import datetime, timezone, timedelta
from flask import Blueprint, session, request, abort, render_template_string, redirect, url_for
from pymongo.errors import PyMongoError
from db import master_collection
from dynamic_structure import money, annual
from admission_policy import category_amount
from admission_details import PROFILE_FIELDS
from fee_heads import MONTHS
from fee_entry import ledger, cents

IST = timezone(timedelta(hours=5, minutes=30))

def class_level(name):
    n = re.sub(r"[^a-z0-9]", "", name.lower())
    if n in ("nursery", "nur"): return -2
    if n == "lkg": return -1
    if n == "ukg": return 0
    m = re.match(r"^(\d+)", n)
    return int(m.group(1)) if m else 999

def next_class(name, classes):
    level = class_level(name)
    candidates = [c for c in classes if class_level(c) == level + 1]
    if level == 10 and len(candidates) > 1:
        return ""
    if level == 11 and len(candidates) > 1:
        suffix = re.sub(r"^\d+(st|nd|rd|th)?[\s_-]*", "", name.lower())
        matches = [c for c in candidates if re.sub(r"^\d+(st|nd|rd|th)?[\s_-]*", "", c.lower()) == suffix]
        return matches[0] if len(matches) == 1 else ""
    return candidates[0] if len(candidates) == 1 else ""

student_promotion_bp = Blueprint("student_promotion", __name__)

@student_promotion_bp.route("/", methods=["GET","POST"])
def index():
    if not session.get("user") or session.get("role") != "admin":
        abort(403)
    sid = session.get("school_id") or "SCHOOL001"
    token = session.setdefault("promotion_csrf", secrets.token_urlsafe(32))
    if request.method == "POST" and not secrets.compare_digest(token, request.form.get("csrf","")):
        abort(403)
    error = ""
    rows, classes, upcoming, current, source_classes = [], [], [], [], []
    src = dst = cls = sec = target = ""
    target_sec = "A"
    configured = []
    suggestions = {}
    outcome = "Pass"
    carry = False
    transport = True
    try:
        db = master_collection.database
        current = list(db.academic_sessions.find({"school_id":sid,"status":"Active"}))
        upcoming = list(db.academic_sessions.find({"school_id":sid,"status":"Upcoming"}).sort("start_year",1))
        src = request.values.get("source") or (current[0]["session_name"] if current else "")
        dst = request.values.get("destination") or (upcoming[0]["session_name"] if upcoming else "")
        s = next((x for x in current if x["session_name"]==src),None)
        d = next((x for x in upcoming if x["session_name"]==dst),None)
        if not s or not d or d["start_year"] != s["start_year"]+1:
            raise ValueError("Select an active session and its immediately following upcoming session.")
        scope = {"school_id":sid,"academic_session":dst}
        col = db.student_sessions
        col.create_index([("school_id",1),("academic_session",1),("adm_code",1)],unique=True)
        roster = list(col.find({"school_id":sid,"academic_session":src,"status":"Active"}))
        source_classes = sorted({str(r.get("class","")) for r in roster if r.get("class")})
        cls = request.values.get("class","")
        sec = request.values.get("section","")
        target = request.values.get("target","")
        target_sec = request.values.get("target_section","A")
        outcome = request.values.get("outcome", "Pass")
        if outcome not in ("Pass", "Fail", "Repeat"):
            raise ValueError("Invalid promotion outcome.")
        carry = request.values.get("carry")=="1"
        transport = request.values.get("transport","1")=="1"
        docs = list(db.fee_structures.find(scope))
        structures = {r["class_name"]:r for r in docs if r.get("amounts")}
        heads = list(db.fee_heads.find({**scope,"active":True}))
        required = {h["code"] for h in heads if h["code"] != "transport_fee"}
        configured = [c for c,r in structures.items() if heads and required.issubset(r["amounts"])]
        names = {r["class_name"].casefold():r["class_name"] for r in docs}
        if sid == "SCHOOL001":
            try:
                legacy = json.loads(Path(__file__).with_name("fee_data.json").read_text(encoding="utf-8"))
                for c in legacy:
                    names.setdefault(c.casefold(), c)
            except (OSError, ValueError):
                pass
        classes = sorted(names.values(), key=lambda c:(class_level(c),c.casefold()))
        suggestions = {c:next_class(c,classes) for c in source_classes}
        if not target and request.form.get("action") != "save":
            target = cls if outcome != "Pass" else suggestions.get(cls,"")
        if target and target not in configured:
            error = "Save the complete fee structure for "+target+" in the destination session before promotion."

        for r in roster:
            if not cls or r.get("class")!=cls or (sec and r.get("sec")!=sec):
                continue
            adm = str(r.get("adm_code","")).strip()
            if not adm:
                continue
            old = col.find_one({**scope,"adm_code":adm})
            row = dict(profile=r,adm=adm,name=r.get("student_name",""),section=r.get("sec",""),old=old, pending=0,error="",total=0)
            try:
                pending = sum(sum(v.values()) for v in ledger(r).values())
                if pending != cents(r.get("balance_fee")):
                    raise ValueError("Stored balance differs from ledger; reconcile first.")
                row["pending"] = pending / 100
                if not r.get("password_hash"):
                    raise ValueError("Parent password missing; reset before promotion.")
            except (ValueError, KeyError, TypeError, ArithmeticError) as e:
                row["error"] = str(e)
                rows.append(row)
                continue
            if target not in configured:
                row["error"] = "Target fee structure not configured" if target else "Select target class"
            else:
                try:
                    amounts = structures[target]["amounts"]
                    fees = {}
                    stand = str(r.get("transport_stand") or "NIL")
                    for h in heads:
                        k = h["code"]
                        if k=="transport_fee":
                            rate=0
                            if transport and stand.upper() not in ("NIL","NONE",""):
                                tr=db.transport_fee_structures.find_one({**scope,"stand_key":stand.casefold(),"active":True})
                                if not tr:
                                    raise ValueError("Configure transport stand: "+stand)
                                rate=money(tr["charges"])
                        else:
                            if k not in amounts:
                                raise ValueError("Save all active fee heads for target class.")
                            rate=0 if k=="admission_fee" else money(amounts[k])
                        rate=category_amount(r.get("catg"),k,rate)
                        fees[k]={"name":h["name"],"amount":rate,"month_percent":h["month_percent"],"annual":annual(rate,h["month_percent"])}
                    total=money(sum(x["annual"] for x in fees.values()))
                    row.update(total=total,fees=fees,stand=stand if transport and "transport_fee" in fees else "NIL")
                except ValueError as e:
                    row["error"]=str(e)
            rows.append(row)
        if request.method=="POST" and request.form.get("action")=="save":
            if target not in configured or target_sec not in ["A","B","C","D","E"] or not cls or not heads:
                raise ValueError("Select valid classes, section and configured fee heads.")
            if outcome != "Pass" and target != cls:
                raise ValueError("Fail or Repeat must retain the current class.")
            if outcome == "Pass" and class_level(target) != class_level(cls)+1:
                raise ValueError("Pass must promote to the next class.")
            selected=set(request.form.getlist("students"))
            chosen=[r for r in rows if r["adm"] in selected]
            if not chosen or len(chosen)!=len(selected) or any(r["error"] or r["old"] for r in chosen):
                raise ValueError("Select eligible students with complete fee configuration.")
            for r in chosen:
                fresh = col.find_one({"_id":r["profile"]["_id"],"school_id":sid,"academic_session":src,"status":"Active"})
                if not fresh or fresh.get("fee_version",0) != r["profile"].get("fee_version",0):
                    raise ValueError("Source changed; reload promotion preview before continuing.")
                pending=r["pending"] if carry else 0
                now = datetime.now(timezone.utc)
                # Carry permanent registration information and scoped document references;
                # session-specific concessions and office approval are not copied.
                profile = {k:v for k,v in r["profile"].items() if k in set(PROFILE_FIELDS)|{"bus_number","photo","password_hash","admission_documents","transport_route_number","pickup_point","drop_point"}}
                profile["transport_required"]="Yes" if r["stand"]!="NIL" else "No"
                profile["transport_start_month"]="April"
                if r["stand"]=="NIL":
                    profile.update(bus_number="",transport_route_number="",pickup_point="",drop_point="")
                col.update_one({**scope,"adm_code":r["adm"]},{"$setOnInsert":{**profile,**scope,"adm_code":r["adm"],"student_name":r["name"],"source_session":src,"source_class":cls,"promotion_outcome":outcome,"carry_pending":carry,"source_fee_version":r["profile"].get("fee_version",0),"source_pending_snapshot":r["pending"],"class":target,"sec":target_sec,"fee_heads":r["fees"],"transport_stand":r["stand"],"transport_charges":r["fees"].get("transport_fee",{}).get("amount",0),"total_fee":r["total"],"previous_pending_fee":pending,"paid_fee":0,"balance_fee":money(r["total"]+pending),"status":"Planned","admission_type":"Promoted","discount":0,"gross_fee":r["total"],"fee_payments":[],"fee_version":0,"created_at":now,"created_at_ist":now.astimezone(IST).isoformat(),"created_by":session["user"]}},upsert=True)
            return redirect(url_for(".index",source=src,destination=dst,**{"class":cls},section=sec,target=target,target_section=target_sec,carry=int(carry),transport=int(transport),outcome=outcome,saved=1))
    except (ValueError,KeyError,TypeError) as e:
        error=str(e)
    except PyMongoError:
        error="Database operation failed. Some records may have been saved; reload before retrying."
    return render_template_string(TEMPLATE,rows=rows,classes=classes,configured=configured,suggestions=suggestions,source_classes=source_classes,current=current,upcoming=upcoming,src=src,dst=dst,cls=cls,sec=sec,target=target,target_sec=target_sec,carry=carry,transport=transport,outcome=outcome,csrf=token,error=error,saved=request.args.get("saved")=="1")

TEMPLATE = """
<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{font:14px Arial;background:#f4f6fa;color:#24354a;padding:16px}main{max-width:1200px;margin:auto;background:white;padding:22px;border-radius:12px}select,button{padding:8px;border:1px solid #bbc6d5;border-radius:5px}button{background:#174c85;color:white;cursor:pointer}table{border-collapse:collapse;width:100%;margin:16px 0}td,th{padding:9px;border-bottom:1px solid #ddd;text-align:left}th{background:#eef3fa}.error{color:#b91c1c}.ok{color:#15803d}.filters{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}.scroll{overflow:auto}
</style></head><body><main><h1>Student Promotion</h1><p>Planning only. Existing admissions, receipts and balances remain unchanged. Admission fee is waived for continuing students. Pending balance is a snapshot and must be reconciled before activation.</p>
{% if error %}<p class="error">{{error}}</p>{% elif saved %}<p class="ok">Promotion plans saved successfully. Final outstanding must be reconciled before activation.</p>{% endif %}
<form method="post"><input type="hidden" name="csrf" value="{{csrf}}">
<div class="filters">
<label>From Session <select name="source">{% for s in current %}<option {% if s.session_name==src %}selected{% endif %}>{{s.session_name}}</option>{% endfor %}</select></label>
<label>To Session <select name="destination" onchange="reloadSession()">{% for s in upcoming %}<option {% if s.session_name==dst %}selected{% endif %}>{{s.session_name}}</option>{% endfor %}</select></label>
<label>Current Class <select name="class" onchange="suggestTarget()"><option value="">Select</option>{% for c in source_classes %}<option {% if c==cls %}selected{% endif %}>{{c}}</option>{% endfor %}</select></label>
<label>Current Section <select name="section"><option value="">All</option>{% for x in "ABCDE" %}<option {% if x==sec %}selected{% endif %}>{{x}}</option>{% endfor %}</select></label>
<label>Result <select name="outcome" onchange="suggestTarget()">{% for x in ["Pass","Fail","Repeat"] %}<option {% if x==outcome %}selected{% endif %}>{{x}}</option>{% endfor %}</select></label>
<label>Promote to Class <select name="target"><option value="">Select class</option>{% for c in classes %}<option value="{{c}}" {% if c==target %}selected{% endif %}>{{c}}{{" (Fee not configured)" if c not in configured else ""}}</option>{% endfor %}</select></label>
<label>New Section <select name="target_section">{% for x in "ABCDE" %}<option {% if x==target_sec %}selected{% endif %}>{{x}}</option>{% endfor %}</select></label>
<label>Carry pending fee <select name="carry"><option value="0">No</option><option value="1" {% if carry %}selected{% endif %}>Yes</option></select></label>
<label>Continue transport <select name="transport"><option value="1">Yes</option><option value="0" {% if not transport %}selected{% endif %}>No</option></select></label>
<button name="action" value="preview">Preview Students</button></div>
<div class="scroll"><table><tr><th><input type="checkbox" onclick="document.querySelectorAll('input[name=students]:not(:disabled)').forEach(x=>x.checked=this.checked)"> Select</th><th>Admission</th><th>Student</th><th>Section</th><th>Old pending</th><th>New annual fee</th><th>Planned total</th><th>Status</th></tr>
{% for r in rows %}<tr><td><input type="checkbox" name="students" value="{{r.adm}}" {% if r.old or r.error or not target %}disabled{% endif %}></td><td>{{r.adm}}</td><td>{{r.name}}</td><td>{{r.section}}</td><td>{{'%.2f'|format(r.pending)}}</td><td>{{'%.2f'|format(r.total)}}</td><td>{{'%.2f'|format(r.total+(r.pending if carry else 0))}}</td><td>{{'Already planned' if r.old else r.error or 'Ready'}}</td></tr>{% endfor %}</table></div>
{% if rows and target in configured %}<button name="action" value="save" onclick="return confirm('Save selected promotion plans?')">Save Promotion</button>{% endif %}</form></main><script>
const suggestions={{suggestions|tojson}};
const form=document.querySelector("form");
function suggestTarget(){
 form.elements.target.value=form.elements.outcome.value==="Pass"?(suggestions[form.elements["class"].value]||""):form.elements["class"].value;
 clearPreview();
}
function clearPreview(){
 document.querySelectorAll("input[name=students]").forEach(x=>{x.checked=false;x.disabled=true;});
 const save=document.querySelector('button[value="save"]');if(save)save.disabled=true;
}
function reloadSession(){
 const q=new URLSearchParams(new FormData(form));q.delete("csrf");q.delete("target");q.delete("students");location.href=location.pathname+"?"+q.toString();
}
form.querySelectorAll("select").forEach(x=>x.addEventListener("change",clearPreview));
</script></body></html>
"""
