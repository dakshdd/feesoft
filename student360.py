"""Read-only student record summary; current school and active session only."""
import re
from collections import defaultdict, Counter
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal
from flask import Blueprint, abort, render_template, request, session, current_app
from db import master_collection
from academic_scope import academic_scope
from fee_entry import ledger, cents
from exam_config import config

bp = Blueprint("student360_bp", __name__)
MONTHS = "April May June July August September October November December January February March".split()
IST = timezone(timedelta(hours=5, minutes=30))
PROFILE = [
    ("dob","Date of birth"), ("doa","Admission date"), ("gender","Gender"),
    ("roll_no","Roll no."), ("blood_group","Blood group"), ("previous_school","Previous school"),
    ("father_name","Father"), ("father_mobile","Father mobile"), ("mother_name","Mother"),
    ("mother_mobile","Mother mobile"), ("contact","Primary contact"), ("parent_email","Parent email"),
    ("guardian_name","Guardian"), ("guardian_mobile","Guardian mobile"),
    ("sibling_name","Sibling"), ("sibling_class","Sibling class"), ("address","Address"),
]
TRANSPORT = [("transport_required","Transport required"), ("bus_number","Bus number"),
    ("transport_stand","Bus stand"), ("transport_route_number","Route no."),
    ("pickup_point","Pickup"), ("drop_point","Drop"), ("transport_start_month","Start month")]

@bp.before_request
def authorize():
    from security_admin import super_admin
    if not session.get("user") or session.get("role") != "admin" or not super_admin():
        abort(403)

@bp.after_request
def private(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Pragma"] = "no-cache"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response

def day(value):
    if isinstance(value, datetime):
        return (value.astimezone(IST) if value.tzinfo else value).date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        try: return date.fromisoformat(value[:10]).isoformat()
        except ValueError: pass
    return ""

def display(value):
    if isinstance(value,(date,datetime)): return day(value)
    if isinstance(value,(str,int,float)): return str(value)[:1000]
    return ""

def money(paise):
    return f"₹{Decimal(paise)/100:,.2f}"

def stored_paise(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0: raise ValueError("Invalid stored payment")
    return value

def fees(s):
    try:
        if not isinstance(s.get("fee_heads"),dict) or "total_fee" not in s:
            raise ValueError("Fee structure absent")
        # Existing Fee Entry is the source of truth, not a separate calculation.
        rows = ledger(s)
        scheduled = cents(s["total_fee"])
        previous = cents(s.get("previous_pending_fee"))
        outstanding = sum(sum(row.values()) for row in rows.values())
        paid = scheduled+previous-outstanding
        if not 0 <= paid <= scheduled+previous: raise ValueError("Fee balance mismatch")
        result=dict(scheduled=scheduled, previous=previous, outstanding=outstanding, paid=paid,
                    rows=[(m,sum(heads.values())) for m,heads in rows.items()], receipts=[])
        for t in s.get("fee_payments", []):
            cancelled=bool(t.get("is_cancelled"))
            if str(t.get("status","")).lower()=="cancelled" and not cancelled:
                raise ValueError("Cancellation mismatch")
            result["receipts"].append(dict(receipt=display(t.get("receipt_no")), date=day(t.get("date_ist") or t.get("date") or t.get("date_utc")), 
                paid=stored_paise(t.get("paid", 0)), late=stored_paise(t.get("late", 0)), mode=display(t.get("mode")), cancelled=cancelled))
        result["receipts"].sort(key=lambda r:r["date"],reverse=True)
        result["receipts"]=result["receipts"][:20]
        return result
    except (ValueError, TypeError, ArithmeticError, KeyError, AttributeError):
        return None

def attendance(db, key, year, today=None):
    today=today or datetime.now(IST).date()
    start=date(year,4,1); end=min(today,date(year+1,3,31))
    records=defaultdict(set)
    aliases={"p":"P","present":"P","a":"A","absent":"A","l":"L","leave":"L"}
    invalid=0
    for r in db.attendance.find(key,{"date":1,"status":1}):
        d=day(r.get("date"))
        if not d: invalid+=1; continue
        if not start.isoformat()<=d<=end.isoformat(): continue
        status=aliases.get(str(r.get("status","")).lower().strip())
        records[d].add(status or "?")
    marks={d:next(iter(status)) for d,status in records.items() if len(status)==1 and "?" not in status}
    invalid+=len(records)-len(marks)
    count=Counter(marks.values())
    monthly=defaultdict(Counter)
    for d,v in marks.items(): monthly[d[:7]][v]+=1
    total=sum(count.values())
    return dict(p=count["P"],a=count["A"],l=count["L"],total=total,rate=round(100*count["P"]/total,1) if total else None,
                monthly=[(m,monthly[m]["P"],monthly[m]["A"],monthly[m]["L"]) for m in sorted(monthly)],
                recent=sorted(marks.items(),reverse=True)[:15],invalid=invalid)

def exams(db, scope, s):
    expected_exams, expected_subjects=config(scope,s.get("class",""))
    raw=defaultdict(lambda:defaultdict(list))
    for r in db.marks.find({**scope,"adm_code":s["adm_code"]},{"exam":1,"subject":1,"marks":1,"max_marks":1}):
        if isinstance(r.get("exam"),str) and isinstance(r.get("subject"),str):
            raw[r["exam"]][r["subject"]].append(r)
    result=[]
    for exam in dict.fromkeys(list(expected_exams)+list(raw)):
        rows=[]; scored=Decimal(0); maximum=Decimal(0); complete=bool(expected_subjects)
        for subject in dict.fromkeys(list(expected_subjects)+list(raw[exam])):
            found=raw[exam][subject]; mark=limit=None; note="Not entered"
            if len(found)==1:
                try:
                    mark=Decimal(str(found[0]["marks"])); limit=Decimal(str(found[0]["max_marks"]))
                    if not mark.is_finite() or not limit.is_finite() or not 0<=mark<=limit or limit<=0: raise ValueError()
                    note="Recorded" if subject in expected_subjects else "Extra subject"
                    if subject in expected_subjects: scored+=mark; maximum+=limit
                    else: complete=False
                except (KeyError, ValueError, ArithmeticError, TypeError):
                    mark=limit=None; note="Review marks"
            elif found: note="Duplicate records"
            if note!="Recorded": complete=False
            rows.append(dict(subject=subject,mark=mark,maximum=limit,note=note))
        result.append(dict(name=exam,rows=rows,complete=complete,entered=sum(r["note"]=="Recorded" for r in rows),
                           expected=len(expected_subjects),rate=round(scored*100/maximum,2) if maximum else None))
    return result

@bp.get("/")
def index():
    scope=academic_scope()
    db=master_collection.database
    q=request.args.get("q","").strip()[:80]
    adm=request.args.get("adm","").strip()[:100]
    roster={**scope,"status":"Active"}
    matches=[]; selected=None; error=""
    fields={"adm_code":1,"student_name":1,"class":1,"sec":1}
    if q:
        matches=list(db.student_sessions.find({**roster,"$or":[{k:{"$regex":re.escape(q),"$options":"i"}} for k in ("adm_code","student_name")]},fields).sort("student_name",1).limit(31))
        if not adm and len(matches)==1: adm=matches[0]["adm_code"]
    if adm:
        # Verify uniqueness inside the authorized current roster, even if the search returned one match.
        found=list(db.student_sessions.find({**roster,"adm_code":{"$regex":"^"+re.escape(adm)+"$","$options":"i"}}).limit(2))
        if len(found)==1: selected=found[0]
        else: error="No unique active student found. Check admission number."
    data=None
    if selected:
        key={**scope,"adm_code":selected["adm_code"]}
        cls=selected.get("class"); sec=selected.get("sec")
        history=list(db.student_sessions.find({"school_id":scope["school_id"],"adm_code":selected["adm_code"]},
            {"academic_session":1,"class":1,"sec":1,"status":1}).sort("academic_session",-1).limit(20))
        homework=list(db.homework.find({**scope,"class":cls,"section":sec},
            {"subject":1,"description":1,"given_date":1,"due_date":1}).sort("given_date",-1).limit(10)) if cls and sec else []
        data=dict(fee=fees(selected),attendance=attendance(db,key,int(scope["academic_session"][:4])),
                  exams=exams(db,scope,selected),history=history,homework=homework,
                  profile=[(label,display(selected.get(k))) for k,label in PROFILE],
                  transport=[(label,display(selected.get(k))) for k,label in TRANSPORT])
    return render_template("student360.html",year=scope["academic_session"],q=q,adm=adm,matches=matches[:30],
        more=len(matches)>30,s=selected,data=data,error=error,money=money)
