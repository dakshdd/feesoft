"""Additional read-only reports and explicit group UPI management."""
from datetime import date,datetime,timezone
from flask import request,session,abort,redirect,url_for,render_template,flash
from db import master_collection
from academic_scope import academic_scope
from school_wing_receipts import config,find_group,class_key
from direct_upi_routing import normalize_account
from school_wing_admin import bp,known_classes,check_overlap

def context():
    sc=academic_scope();db=master_collection.database
    return db,sc,config(db,sc["school_id"])

@bp.route("/upi",methods=["GET","POST"])
def upi():
    db,sc,cfg=context();sid=sc["school_id"]
    school=db.school_master.find_one({"school_id":sid}) or {}
    from school_wing_admin import secrets
    token=session.setdefault("wing_csrf",secrets.token_urlsafe(32))
    error=""
    if request.method=="POST":
        try:
            if int(request.form.get("rev","-1"))!=cfg["rev"]:raise ValueError("Settings changed. Reload.")
            action=request.form.get("action")
            mode=cfg.get("upi_mode","legacy")
            accounts=cfg.get("upi_accounts",{})
            if action=="pause":
                if mode!="active":raise ValueError("Group QR mode is not active.")
                mode="paused"
            elif action=="legacy":
                if request.form.get("verified")!="yes":raise ValueError("Confirm the receiving accounts before switching.")
                mode="legacy"
            elif action in ("save","activate"):
                if mode=="active":raise ValueError("Pause group QR first before editing accounts.")
                accounts={}
                for g in cfg.get("groups",[]):
                    prefix=g["prefix"]
                    a=normalize_account(request.form.get(prefix+"_id"),request.form.get(prefix+"_name"))
                    if not a:raise ValueError("Enter a valid UPI ID and holder for "+g["label"])
                    if a["upi_id"].casefold() in {x["upi_id"].casefold() for x in accounts.values()}:raise ValueError("Separate groups must use distinct UPI IDs.")
                    accounts[prefix]=a
                if not accounts:raise ValueError("Create school groups first.")
                if action=="activate":
                    if request.form.get("verified")!="yes":raise ValueError("Confirm both deployments and receiving accounts.")
                    if not cfg["enabled"] or school.get("direct_upi_enabled") is not True:raise ValueError("Enable group numbering and Direct UPI first.")
                    mapping=check_overlap(cfg["groups"])
                    if any(class_key(c) not in mapping for c in known_classes(db,sc)):raise ValueError("Map every active class first.")
                    mode="active"
            else:abort(400)
            result=db.school_wing_settings.update_one({"_id":sid,"rev":cfg["rev"]},{"$set":{"upi_mode":mode,"upi_accounts":accounts,"upi_updated_at":datetime.now(timezone.utc),"upi_updated_by":session["user"]},"$inc":{"rev":1}})
            if not result.modified_count:raise ValueError("Settings changed. Reload; create a group first if needed.")
            flash("Direct UPI group settings saved. Existing QR requests are unchanged.","success")
            return redirect(url_for(".upi"),code=303)
        except (ValueError,TypeError) as exc:error=str(exc)
    return render_template("school_wing_upi.html",cfg=cfg,token=token,error=error,school=school)

def receipt_day(t):
    v=t.get("date_ist") or t.get("date")
    if isinstance(v,datetime):return v.date()
    if isinstance(v,date):return v
    if isinstance(v,str):
        try:return date.fromisoformat(v[:10])
        except ValueError:return None
    return None

@bp.route("/reports")
def reports():
    from fee_entry import ledger
    db,sc,cfg=context();groups=cfg.get("groups",[])
    group=request.args.get("group","all");kind=request.args.get("kind","collection")
    lookup={g["prefix"]:g["label"] for g in groups}
    if group not in {"all","legacy"}|set(lookup) or kind not in ("collection","outstanding","students"):abort(400)
    year=int(sc["academic_session"][:4]);first=date(year,4,1);last=date(year+1,3,31)
    try:
        start=date.fromisoformat(request.args.get("from",first.isoformat()));end=date.fromisoformat(request.args.get("to",last.isoformat()))
        if not first<=start<=end<=last:raise ValueError()
    except ValueError:abort(400,description="Choose dates inside the active academic session.")
    rows=[];total=0;fine=0;bad=0
    def match(k):return group=="all" or group==(k or "legacy")
    query=sc if kind=="collection" else {**sc,"status":"Active"}
    for s in db.student_sessions.find(query):
        identity=[s.get("adm_code",""),s.get("student_name",""),s.get("class",""),s.get("sec","")]
        if kind=="collection":
            for t in s.get("fee_payments",[]):
                if t.get("is_cancelled") or str(t.get("status","")).casefold() in ("cancelled","canceled","reversed","void"):continue
                k=t.get("school_wing_prefix","")
                if not match(k):continue
                d=receipt_day(t);paid=t.get("paid");late=t.get("late",0)
                if not d or type(paid) is not int or type(late) is not int or min(paid,late)<0:bad+=1;continue
                if not start<=d<=end:continue
                rows.append([d.isoformat(),t.get("receipt_no",""),t.get("school_wing_label") or lookup.get(k,"Legacy / unassigned"),t.get("adm_code",identity[0]),t.get("student_name",identity[1]),t.get("class",identity[2]),t.get("section",identity[3]),t.get("mode",""),f"{paid/100:.2f}",f"{late/100:.2f}",f"{(paid+late)/100:.2f}"])
                total+=paid;fine+=late
        else:
            g=find_group({**cfg,"enabled":True},s.get("class"));k=g["prefix"] if g else ""
            if not match(k):continue
            label=lookup.get(k,"Legacy / unassigned")
            if kind=="students":rows.append([label,*identity]);continue
            try:
                fees=ledger(s);prev=sum(fees.get("Previous Pending",{}).values());amount=sum(sum(x.values()) for x in fees.values())
            except (ValueError,TypeError,ArithmeticError,KeyError):bad+=1;continue
            if amount<=0:continue
            rows.append([label,*identity,f"{prev/100:.2f}",f"{(amount-prev)/100:.2f}",f"{amount/100:.2f}"])
            total+=amount
    rows.sort(key=lambda r:tuple(str(x) for x in r[:5]))
    headers={"collection":["Date","Receipt","Group at posting","Admission","Student","Class","Section","Mode","Fee (₹)","Fine (₹)","Total (₹)"],"outstanding":["Current group","Admission","Student","Class","Section","Previous (₹)","Session (₹)","Total (₹)"],"students":["Current group","Admission","Student","Class","Section"]}[kind]
    return render_template("school_wing_reports.html",kind=kind,group=group,groups=groups,rows=rows,headers=headers,total=total,fine=fine,bad=bad,year=sc["academic_session"],start=start.isoformat(),end=end.isoformat(),first=first.isoformat(),last=last.isoformat())
