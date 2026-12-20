"""School Group Master and active-session collection report."""
import re,secrets,hmac
from datetime import datetime,timezone,date,timedelta
from collections import Counter
from flask import Blueprint,request,session,abort,redirect,url_for,flash,render_template
from pymongo.errors import DuplicateKeyError
from db import master_collection
from academic_scope import academic_scope
from school_wing_receipts import PREFIX,FIELDS,class_key,config,find_group
# DAKSH GROUP PRINT BRANDING
from school_wing_print import save_logo, logo_data

bp=Blueprint("school_wing_bp",__name__)

@bp.before_request
def guard():
    from security_admin import super_admin
    if not session.get("user") or session.get("role")!="admin" or not super_admin():abort(403)
    if request.method=="POST":
        got=request.form.get("csrf","");expected=session.get("wing_csrf","")
        if not expected or not got.isascii() or not hmac.compare_digest(got,expected):abort(403)
@bp.after_request
def no_cache(r):
    r.headers["Cache-Control"]="private, no-store";return r

def valid_text(name,maxlen,required=False):
    s=request.form.get(name,"").strip()
    if len(s)>maxlen or (required and not s):raise ValueError("Invalid "+name.replace("_"," "))
    return s

def known_classes(db,sc):
    return sorted({str(x).strip() for x in db.student_sessions.distinct("class",{**sc,"status":"Active"}) if x})

def check_overlap(groups):
    all_keys={}
    for g in groups:
        for cls in g["classes"]:
            k=class_key(cls)
            if k in all_keys:raise ValueError(f"Class {cls} already assigned to {all_keys[k]}.")
            all_keys[k]=g["label"]
    return all_keys

def add_counter(db,sid,prefix,start):
    # Prefixes are permanently reserved globally. Distinct school groups cannot share them.
    existing=db.school_wing_counters.find_one({"_id":prefix})
    if existing:
        if existing.get("school_id")==sid and existing.get("start")==start:return
        raise ValueError("Receipt prefix is already reserved. Choose a different prefix.")
    regex="^"+re.escape(prefix)+"-"
    if db.student_sessions.find_one({"fee_payments.receipt_no":{"$regex":regex,"$options":"i"}},{"_id":1}) or db.transactions.find_one({"receipt_no":{"$regex":regex,"$options":"i"}},{"_id":1}):
        raise ValueError("That prefix already exists in historical receipts. Choose a different prefix.")
    try:db.school_wing_counters.insert_one({"_id":prefix,"school_id":sid,"seq":start-1,"start":start})
    except DuplicateKeyError:raise ValueError("Receipt prefix is already reserved. Reload.")

def write_cfg(db,sid,old,groups,enabled):
    db.school_wing_settings.update_one({"_id":sid},{"$setOnInsert":{"rev":0,"enabled":False,"groups":[]}},upsert=True)
    result=db.school_wing_settings.update_one({"_id":sid,"rev":old["rev"]},{"$set":{"groups":groups,"enabled":enabled,"updated_by":session["user"],"updated_at":datetime.now(timezone.utc)},"$inc":{"rev":1}})
    if not result.modified_count:raise ValueError("Settings changed in another window. Reload and retry.")

def report(db,sc,cfg,start,end):
    # Historic grouping is determined by the receipt snapshot, never by today's class.
    groups={g["prefix"]:g["label"] for g in cfg.get("groups",[])}
    rows={k:dict(label=v,students=0,receipts=0,fee=0,fine=0) for k,v in groups.items()}
    rows[""]=dict(label="Legacy / unassigned",students=0,receipts=0,fee=0,fine=0)
    def get(k,label):
        if k not in rows:rows[k]=dict(label=label or k,students=0,receipts=0,fee=0,fine=0)
        return rows[k]
    invalid=0
    for s in db.student_sessions.find(sc,{"class":1,"status":1,"fee_payments":1}):
        if s.get("status")=="Active":
            g=find_group({**cfg,"enabled":True},s.get("class"));get(g["prefix"] if g else "",g["label"] if g else "")["students"]+=1
        for t in s.get("fee_payments",[]):
            if t.get("is_cancelled") or str(t.get("status","")).casefold() in ("cancelled","canceled","void","reversed"):continue
            d=t.get("date_ist") or t.get("date")
            if isinstance(d,datetime):d=d.date()
            elif isinstance(d,str):
                try:d=date.fromisoformat(d[:10])
                except ValueError:d=None
            paid=t.get("paid");late=t.get("late",0)
            if not isinstance(d,date) or not isinstance(paid,int) or not isinstance(late,int) or paid<0 or late<0:invalid+=1;continue
            if not start<=d<=end:continue
            r=get(t.get("school_wing_prefix",""),t.get("school_wing_label",""))
            r["receipts"]+=1;r["fee"]+=paid;r["fine"]+=late
    totals={k:sum(r[k] for r in rows.values()) for k in ("students","receipts","fee","fine")}
    return rows,totals,invalid

@bp.route("/",methods=["GET","POST"])
def index():
    sc=academic_scope();sid=sc["school_id"];db=master_collection.database
    cfg=config(db,sid);groups=cfg.get("groups",[]);available=known_classes(db,sc)
    token=session.setdefault("wing_csrf",secrets.token_urlsafe(32))
    error=""
    if request.method=="POST":
        try:
            if int(request.form.get("rev","-1"))!=cfg["rev"]:raise ValueError("Settings changed. Reload.")
            action=request.form.get("action")
            if action=="save":
                if cfg.get("upi_mode")=="active":raise ValueError("Pause group Direct UPI before editing groups.")
                prefix=valid_text("prefix",15,True).upper()
                if not PREFIX.fullmatch(prefix) or prefix=="REC":raise ValueError("Prefix must be 2–15 letters/digits, beginning with a letter, and not REC.")
                old=next((g for g in groups if g["prefix"]==prefix),None)
                edit=request.form.get("edit","")
                if edit and (not old or edit!=prefix):raise ValueError("Existing receipt prefix cannot be changed.")
                if old and not edit:raise ValueError("Prefix already exists; use Edit.")
                if not old and len(groups)>=30:raise ValueError("Maximum 30 groups.")
                start=old["start"] if old else int(request.form.get("start","1"))
                if not 1<=start<=999999999:raise ValueError("Starting number must be between 1 and 999999999.")
                classes=list(dict.fromkeys(x.strip() for x in re.split(r"[,\n]+",valid_text("classes",3000)) if x.strip()))
                if len(classes)>100 or any(len(x)>80 for x in classes):raise ValueError("Class list too long.")
                group={"prefix":prefix,"label":valid_text("label",100,True),"start":start,"classes":classes,
                       **{k:valid_text(k,400 if k=="address" else 150,k in ("school_name","address")) for k in FIELDS}}
                new=[group if g["prefix"]==prefix else g for g in groups] if old else groups+[group]
                check_overlap(new)
                group["logo_id"]=old.get("logo_id","") if old else ""
                upload=request.files.get("group_logo")
                if upload and upload.filename:group["logo_id"]=save_logo(db,sid,upload)
                elif request.form.get("remove_logo")=="yes":group["logo_id"]=""
                if not old:add_counter(db,sid,prefix,start)
                write_cfg(db,sid,cfg,new,cfg.get("enabled") is True)
                flash("School group saved. Existing receipts unchanged.","success")
            elif action in ("enable","disable"):
                if action=="enable":
                    if request.form.get("verified")!="yes":raise ValueError("Confirm both school and parent apps are updated first.")
                    mapping=check_overlap(groups)
                    missing=[c for c in available if class_key(c) not in mapping]
                    if not groups or missing:raise ValueError("Assign all active classes first: "+", ".join(missing))
                    for g in groups:
                        if not db.school_wing_counters.find_one({"_id":g["prefix"],"school_id":sid}):raise ValueError("Missing counter for "+g["prefix"])
                if action=="disable" and cfg.get("upi_mode")=="active":raise ValueError("Pause group Direct UPI before pausing numbering.")
                write_cfg(db,sid,cfg,groups,action=="enable")
                # DAKSH SCHOOL GROUP EXTENDED
                flash("Group numbering enabled." if action=="enable" else "Group numbering paused. New receipts use REC; counters preserved.","success")
            else:abort(400)
            return redirect(url_for(".index"),code=303)
        except (ValueError,TypeError,ArithmeticError) as exc:error=str(exc)
    year=int(sc["academic_session"][:4]);first=date(year,4,1);last=date(year+1,3,31)
    try:
        start=date.fromisoformat(request.args.get("from",first.isoformat()));end=date.fromisoformat(request.args.get("to",last.isoformat()))
        if not first<=start<=end<=last:raise ValueError()
    except ValueError:abort(400,description="Choose report dates in the active session.")
    rows,totals,invalid=report(db,sc,cfg,start,end)
    counters={x["_id"]:x.get("seq",0)+1 for x in db.school_wing_counters.find({"school_id":sid})}
    mapping=check_overlap(groups)
    missing=[c for c in available if class_key(c) not in mapping]
    edit=next((g for g in groups if g["prefix"]==request.args.get("edit")),None)
    return render_template("school_wing_master.html",year=sc["academic_session"],cfg=cfg,available=available,missing=missing,edit=edit,
           token=token,error=error,logo_preview=logo_data(db,sid,edit.get("logo_id")) if edit else "",counters=counters,rows=rows,totals=totals,invalid=invalid,start=start.isoformat(),end=end.isoformat(),first=first.isoformat(),last=last.isoformat())
