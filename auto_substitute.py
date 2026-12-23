"""Daily substitute recommendations sharing the existing timetable state and revision."""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone, timedelta
import hashlib
import hmac
import json
import secrets
from flask import Blueprint, abort, session, request, render_template, redirect, url_for, flash
from db import school_db as db, teachers_collection
from academic_scope import academic_scope

bp=Blueprint("auto_substitute_bp",__name__)
IST=timezone(timedelta(hours=5,minutes=30))
DAYS=("Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday")
from staff_leave import STAFF_STATUSES as STATUS, ABSENT_OR_LEAVE
def norm(s): return str(s or "").strip().casefold()
def today(): return datetime.now(IST).date()
def slot_key(s): return (s["class_name"],s["period"])

@bp.before_request
def guard():
    from security_admin import super_admin
    if not session.get("user") or session.get("role")!="admin" or not super_admin(): abort(403)
    if request.method=="POST":
        token=session.get("auto_sub_csrf","")
        got=request.form.get("csrf","")
        if not token or not got.isascii() or not hmac.compare_digest(token,got): abort(403)

@bp.after_request
def no_cache(response):
    response.headers["Cache-Control"]="private, no-store"
    response.headers["Referrer-Policy"]="no-referrer"
    return response

def load(sc,d):
    sid=sc["school_id"]; key=sid+":"+sc["academic_session"]
    state=db.timetable_state.find_one({"_id":key,**sc})
    if state is None: state={"_id":key,**sc,"rev":None,"periods":[],"mappings":[],"slots":[],"subs":[]}
    ids=[sid,"SCH001"] if sid=="SCHOOL001" else [sid]
    teachers={str(t["_id"]):t for t in teachers_collection.find({"school_id":{"$in":ids},"type":"Teacher"},
                  {"name":1,"subject":1,"status":1,"joining_date":1})}
    active={k for k,t in teachers.items() if t.get("status")=="Active" and
            (not t.get("joining_date") or str(t["joining_date"])[:10]<=d)}
    marks=defaultdict(set)
    for r in teachers_collection.database.staff_attendance.find({"school_id":sid,"date":d},{"staff_id":1,"status":1}):
        marks[str(r.get("staff_id"))].add(r.get("status",""))
    status={t:(next(iter(marks[t])) if len(marks[t])==1 and next(iter(marks[t])) in STATUS else "?" if marks[t] else "") for t in teachers}
    return state,teachers,active,status

def make_plan(state,teachers,active,status,d):
    day=DAYS[date.fromisoformat(d).weekday()]
    periods={p["name"]:p for p in state.get("periods",[]) if not p.get("break_time")}
    slots=[s for s in state.get("slots",[]) if s.get("day")==day and s.get("period") in periods]
    subs=[s for s in state.get("subs",[]) if s.get("date")==d]
    workload=Counter(s["teacher"] for s in slots);workload.update(s["teacher"] for s in subs)
    covered={slot_key(s):s for s in subs}
    busy=defaultdict(set)
    for s in slots+subs: busy[s["period"]].add(s["teacher"])
    mapped={(m["teacher"],norm(m["class_name"]),norm(m["subject"])) for m in state.get("mappings",[])}
    subject_pairs={(t,subject) for t,_,subject in mapped}
    targets=[s for s in slots if status.get(s["teacher"]) in ABSENT_OR_LEAVE and s["teacher"] in active]
    unknown=[s for s in slots if s["teacher"] not in active or status.get(s["teacher"]) not in (("P",)+ABSENT_OR_LEAVE)]
    targets.sort(key=lambda s:(periods[s["period"]]["start"],s["class_name"],s["subject"]))
    proposals=[];unfilled=[];already=[]
    for period in sorted(periods,key=lambda p:periods[p]["start"]):
        options={};pending=[]
        for s in [r for r in targets if r["period"]==period]:
            if slot_key(s) in covered:
                already.append(covered[slot_key(s)]);continue
            pending.append(s); subject=norm(s["subject"]);cls=norm(s["class_name"])
            candidates=[]
            for t in active:
                if status.get(t)!="P" or t in busy[period]:continue
                if (t,cls,subject) in mapped: rank=0; reason="Mapped to this class & subject"
                elif (t,subject) in subject_pairs:rank=1;reason="Mapped to this subject"
                elif subject and norm(teachers[t].get("subject"))==subject:rank=2;reason="Matching teacher subject"
                else:continue
                candidates.append((rank,workload[t],norm(teachers[t].get("name")),t,reason))
            options[slot_key(s)]=sorted(candidates)
        # Maximum matching within each period; helps avoid assigning the only available
        # teacher to a class that has other eligible choices.
        owner={};selected={}
        def augment(k,seen):
            for rank,load,name,t,reason in options[k]:
                if t in seen: continue
                seen.add(t)
                if t not in owner or augment(owner[t],seen):
                    owner[t]=k;selected[k]=(t,reason);return True
            return False
        for s in sorted(pending,key=lambda r:(len(options[slot_key(r)]),r["class_name"])):
            augment(slot_key(s),set())
        for s in pending:
            k=slot_key(s)
            if k not in selected:
                unfilled.append(dict(s,reason="No free, present teacher with matching subject" if not options[k] else "Matching teachers needed for other classes in this period"));continue
            t,reason=selected[k]
            proposals.append(dict(date=d,class_name=s["class_name"],period=s["period"],subject=s["subject"],teacher=t,original=s["teacher"],reason=reason,load=workload[t]))
            workload[t]+=1
    # Show saved substitutes that need review when attendance has subsequently changed.
    saved=[]
    for sub in subs:
        original_slot=next((x for x in slots if slot_key(x)==slot_key(sub)),None)
        issues=[]
        if status.get(sub["teacher"])!="P" or sub["teacher"] not in active:issues.append("Substitute is no longer confirmed present")
        if not original_slot or original_slot["teacher"]!=sub["original"]:issues.append("Original timetable changed")
        if status.get(sub["original"]) not in ABSENT_OR_LEAVE:issues.append("Original teacher not marked absent/leave")
        if any(x["teacher"]==sub["teacher"] and x["period"]==sub["period"] for x in slots):issues.append("Regular period conflict")
        saved.append(dict(sub,issues=issues,subject=original_slot["subject"] if original_slot else sub.get("subject","—")))
    return dict(proposals=proposals,unfilled=unfilled,unknown=unknown,saved=saved,
                targets=len(targets),already=len(already),slots=len(slots),absent=sum(status.get(t) in ABSENT_OR_LEAVE for t in active),
                present=sum(status.get(t)=="P" for t in active),not_marked=sum(status.get(t) not in STATUS for t in active))

def signature(token,state,plan,d,status):
    payload=json.dumps([state["_id"],state["rev"],d,plan["proposals"],sorted(status.items())],sort_keys=True,separators=(",",":"))
    return hmac.new(token.encode(),payload.encode(),hashlib.sha256).hexdigest()

def update(state,subs,event):
    return db.timetable_state.update_one({"_id":state["_id"],"school_id":state["school_id"],"academic_session":state["academic_session"],"rev":state["rev"]},
        {"$set":{"subs":subs},"$inc":{"rev":1},"$push":{"auto_sub_audit":{"$each":[event],"$slice":-500}}}).modified_count==1

@bp.route("/",methods=["GET","POST"])
def index():
    sc=academic_scope(); y=int(sc["academic_session"][:4]);start=date(y,4,1);end=date(y+1,3,31)
    current=today(); default=min(max(current,start),end)
    token=session.setdefault("auto_sub_csrf",secrets.token_urlsafe(32))
    try:
        d=date.fromisoformat(request.values.get("date",default.isoformat()))
        if not start<=d<=end:raise ValueError()
    except ValueError:abort(400,description="Choose a date within the active academic session.")
    ds=d.isoformat()
    state,teachers,active,status=load(sc,ds)
    plan=make_plan(state,teachers,active,status,ds)
    sig=signature(token,state,plan,ds,status)
    if request.method=="POST":
        action=request.form.get("action")
        if action=="confirm":
            provided=request.form.get("signature","")
            if d>current or not plan["proposals"] or not provided.isascii() or not hmac.compare_digest(sig,provided):
                flash("Preview changed, is empty, or is for a future date. Review the current plan and try again.","error")
            else:
                before=state.get("subs",[])
                # Existing timetable manual edits share the same rev. No partial commits.
                items=[dict(p,source="auto_substitute",assignment_id=secrets.token_hex(12),assigned_by=session["user"],
                     assigned_at=datetime.now(timezone.utc)) for p in plan["proposals"]]
                event={"action":"assign","date":ds,"actor":session["user"],"at":datetime.now(timezone.utc),"items":items}
                if update(state,before+items,event):flash(f"{len(items)} substitute periods confirmed.","success")
                else:flash("Timetable changed concurrently. Review again.","error")
        elif action=="cancel":
            ident=request.form.get("assignment_id","")
            items=[s for s in state.get("subs",[]) if s.get("source")=="auto_substitute" and s.get("assignment_id")==ident and s.get("date")==ds]
            if len(items)!=1:flash("Assignment not found. Reload and review.","error")
            else:
                event={"action":"cancel","date":ds,"actor":session["user"],"at":datetime.now(timezone.utc),"items":items}
                if update(state,[s for s in state["subs"] if s is not items[0]],event):flash("Substitution cancelled; the original timetable is unchanged.","success")
                else:flash("Timetable changed concurrently. Reload.","error")
        else:abort(400)
        return redirect(url_for(".index",date=ds))
    names={k:t.get("name") or k for k,t in teachers.items()}
    return render_template("auto_substitute.html",year=sc["academic_session"],date=ds,day=DAYS[d.weekday()],
        start=start.isoformat(),end=end.isoformat(),today=current.isoformat(),future=d>current,
        plan=plan,names=names,token=token,sig=sig,has_timetable=bool(state.get("slots")),status=status,
        statuses=STATUS,periods={p["name"]:p for p in state.get("periods",[])})
