from flask import Blueprint, request, render_template_string
transport_bp=Blueprint("transport_bp",__name__)
from flask import session, redirect, url_for, abort, render_template
from fee_entry import scope, roster, col, ledger, gross_rows, cents, balance, MONTHS, YEAR, IST
from datetime import datetime
from copy import deepcopy
import secrets, re

def admin():
    if not session.get("user") or session.get("role")!="admin": abort(403)
    return scope()

@transport_bp.route("/", methods=["GET","POST"])
def transport_home():
    admin()
    return redirect(url_for("transport_settings.index",academic_session=YEAR))

def schedule(s):
    h=s.get("fee_heads",{}).get("transport_fee",{})
    rate=h.get("amount",0)
    stand=s.get("transport_stand","NIL")
    bus=s.get("bus_no",s.get("bus_number",""))
    return deepcopy(s.get("transport_assignments") or {m:{"stand":stand,"bus":bus,"rate":rate,"percent":h.get("month_percent",{}).get(m,0)} for m in MONTHS})

def settings_scope(key):
    return {k: key[k] for k in ("school_id", "academic_session")}

def proposed(s, month, action, stand, bus, key):
    if month not in MONTHS or action not in ("start","stop","change"): raise ValueError("Invalid action or month")
    ledger(s)
    db=col.database
    h=db.fee_heads.find_one({**settings_scope(key),"code":"transport_fee","active":True})
    rate=0
    if action!="stop":
        r=db.transport_fee_structures.find_one({**settings_scope(key),"stand":stand,"active":True})
        if not h or not r: raise ValueError("Select an active transport stand and fee head")
        rate=cents(r["charges"])/100
    else: stand="NIL"; bus=""
    assignments=schedule(s)
    for m in MONTHS[MONTHS.index(month):]:
        assignments[m]={"stand":stand,"bus":bus,"rate":rate,"percent":h["month_percent"][m] if h else 0}
    n=deepcopy(s)
    n["transport_assignments"]=assignments
    from decimal import Decimal, ROUND_HALF_UP
    n["transport_monthly_due"]={m:int((Decimal(cents(v["rate"]))*Decimal(str(v["percent"]))/100).quantize(Decimal("1"),rounding=ROUND_HALF_UP))/100 for m,v in assignments.items()}
    n["fee_heads"].setdefault("transport_fee",{"name":h["name"] if h else "Transport Fee","amount":0,"month_percent":dict.fromkeys(MONTHS,0),"annual":0})
    n["fee_heads"]["transport_fee"]["annual"]=sum(cents(v) for v in n["transport_monthly_due"].values())/100
    gross=sum(sum(r.values()) for r in gross_rows(n).values())
    n["gross_fee"]=gross/100
    n["total_fee"]=(gross-cents(n.get("discount")))/100
    remaining=balance(ledger(n))
    n["balance_fee"]=remaining/100
    n["paid_fee"]=(cents(n["total_fee"])+cents(n.get("previous_pending_fee"))-remaining)/100
    return n

@transport_bp.route("/student",methods=["GET","POST"])
def student_transport():
    key=admin()
    token=session.setdefault("transport_change_csrf",secrets.token_urlsafe(32))
    adm=request.values.get("adm_code","").strip()
    q=request.args.get("q","").strip()
    students=list(col.find({**key,"$or":[{k:{"$regex":re.escape(q),"$options":"i"}} for k in ("adm_code","student_name")]},{"adm_code":1,"student_name":1}).limit(100)) if q else []
    s=roster(adm) if adm else None
    stands=list(col.database.transport_fee_structures.find({**settings_scope(key),"active":True}).sort("stand",1))
    error=""; preview=None
    values={k:request.form.get(k,"") for k in ("month","action","stand","bus_no")}
    if request.method=="POST":
        if not secrets.compare_digest(token,request.form.get("csrf","")): abort(403)
        if not s: abort(404)
        try:
            version=s.get("fee_version",0)
            if request.form.get("version")!=str(version): raise ValueError("Student changed; reload and retry")
            preview=proposed(s,values["month"],values["action"],values["stand"],values["bus_no"][:80],key)
            import hashlib,json
            signature=hashlib.sha256(json.dumps(preview["transport_assignments"],sort_keys=True).encode()).hexdigest()
            if request.form.get("confirm"):
                if request.form.get("signature")!=signature: raise ValueError("Settings changed; preview again")
                filt={**key,"_id":s["_id"],"fee_version":version if "fee_version" in s else {"$exists":False}}
                fields={k:preview[k] for k in ("transport_assignments","transport_monthly_due","fee_heads","gross_fee","total_fee","balance_fee","paid_fee")}
                event={**values,"by":session["user"],"at":datetime.now(IST).isoformat(),"previous":schedule(s)}
                if not col.update_one(filt,{"$set":fields,"$inc":{"fee_version":1},"$push":{"transport_history":event}}).modified_count: raise ValueError("Student changed; reload and retry")
                return redirect(url_for(".student_transport",adm_code=adm,saved=1))
            preview["signature"]=signature
        except (ValueError,ArithmeticError,KeyError,TypeError) as e:
            error="Change blocked: "+str(e); preview=None
    return render_template_string(STUDENT_PAGE,s=s,students=students,q=q,adm=adm,stands=stands,months=MONTHS,old=schedule(s) if s else {},preview=preview,values=values,csrf=token,error=error,year=YEAR,saved=request.args.get("saved"))

STUDENT_PAGE="""<!doctype html><meta charset="utf-8"><style>body{font:14px Arial;background:#f4f6fa;color:#24354a}main{max-width:1050px;margin:20px auto;background:white;padding:22px}input,select,button{padding:8px;margin:4px}table{width:100%;border-collapse:collapse}td,th{padding:7px;border:1px solid #ddd}th{background:#eaf1fa}button{background:#174c85;color:white;border:0}</style><main><h2>Student Transport Management | {{year}}</h2><form method="get"><input name="q" value="{{q}}" placeholder="Admission no / Student name"><button>Search</button></form>{% for r in students %}<div><a href="{{url_for('.student_transport',adm_code=r.adm_code)}}">{{r.adm_code}} - {{r.student_name}}</a></div>{% endfor %}{% if error %}<p style="color:red">{{error}}</p>{% endif %}{% if saved %}<p>Transport change saved.</p>{% endif %}{% if s %}<h3>{{s.student_name}} | {{s.adm_code}} | {{s.class}} {{s.sec}}</h3><form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="adm_code" value="{{adm}}"><input type="hidden" name="version" value="{{s.get('fee_version',0)}}"><select name="action">{% for a in ['start','stop','change'] %}<option {% if values.action==a %}selected{% endif %}>{{a}}</option>{% endfor %}</select><select name="month">{% for m in months %}<option {% if values.month==m %}selected{% endif %}>{{m}}</option>{% endfor %}</select>{% if not stands %}<p style="color:#b91c1c">No active stands configured for {{year}}. <a href="{{url_for('transport_settings.index',academic_session=year|string)}}">Open Transport Master</a>. You can still stop existing transport.</p>{% endif %}<select name="stand"><option value="">Select stand</option>{% for r in stands %}<option value="{{r.stand}}" {% if values.stand==r.stand %}selected{% endif %}>{{r.stand}} ({{r.charges}})</option>{% endfor %}</select><input name="bus_no" placeholder="Bus number" value="{{values.bus_no}}" maxlength="80"><button>Preview</button></form><table><tr><th>Month</th><th>Existing stand / bus</th><th>Existing charge</th>{% if preview %}<th>New stand / bus</th><th>New charge</th>{% endif %}</tr>{% for m in months %}<tr><td>{{m}}</td><td>{{old[m].stand}} / {{old[m].bus}}</td><td>{{'%.2f'|format(old[m].rate*old[m].percent/100)}}</td>{% if preview %}<td>{{preview.transport_assignments[m].stand}} / {{preview.transport_assignments[m].bus}}</td><td>{{'%.2f'|format(preview.transport_monthly_due[m])}}</td>{% endif %}</tr>{% endfor %}</table><p>Total fee: {{s.total_fee}} | Balance: {{s.balance_fee}}</p>{% if preview %}<p>Revised total: {{preview.total_fee}} | Revised balance: {{preview.balance_fee}}</p><form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="adm_code" value="{{adm}}"><input type="hidden" name="version" value="{{s.get('fee_version',0)}}"><input type="hidden" name="signature" value="{{preview.signature}}">{% for k,v in values.items() %}<input type="hidden" name="{{k}}" value="{{v}}">{% endfor %}<button name="confirm" value="1" onclick="return confirm('Save transport change?')">Confirm & Save</button></form>{% endif %}<h3>History</h3>{% for h in s.get('transport_history',[]) %}<p>{{h.at}} | {{h.month}} | {{h.action}} | {{h.stand}} | {{h.by}}</p>{% endfor %}{% endif %}</main>"""

@transport_bp.route("/report")
def transport_report():
    key=admin()
    month=request.args.get("month","April")
    if month not in MONTHS: abort(400)
    filters={k:request.args.get(k,"") for k in ("class","sec","stand","bus")}
    rows=[]
    for s in col.find(key):
        a=schedule(s)[month]
        if a["stand"] in ("","NIL",None): continue
        row={k:s.get(k,"") for k in ("adm_code","student_name","class","sec","father_name","contact")}
        row.update(stand=a["stand"],bus=a["bus"],rate=a["rate"],due=s.get("transport_monthly_due",{}).get(month,round(a["rate"]*a["percent"]/100,2)))
        rows.append(row)
    options={k:sorted({str(r[k]) for r in rows if r[k]}) for k in filters}
    rows=[r for r in rows if all(not v or str(r[k])==v for k,v in filters.items())]
    return render_template("transport_report.html",rows=rows,months=MONTHS,month=month,filters=filters,options=options,total=sum(r["due"] for r in rows))
