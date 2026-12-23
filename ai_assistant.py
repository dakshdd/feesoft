"""Ask Daksh D: local, read-only, rule-based school reporting.
Uses the same active student-session scope and integer-paise ledger as Fee Entry.
No LLM, external network, paid API, arbitrary database query or record updates.
"""
import calendar
import re
import secrets
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, session, request, jsonify
from werkzeug.exceptions import HTTPException
from db import master_collection, teachers_collection

ai_bp = Blueprint("ai_bp", __name__)
IST = timezone(timedelta(hours=5, minutes=30))
MONTHS = "April May June July August September October November December January February March".split()
CAL = [calendar.month_name[i] for i in range(1,13)]
MAX_STUDENTS = 15000
HELP = ("Ask one school-data question at a time.\n"
        "• Aaj kitni fee collect hui?\n• This month fee collection\n"
        "• Class 5 section A pending fee December\n• Class 5 defaulters December\n"
        "• Total students / Class-wise boys and girls\n• New admissions\n"
        "• Staff attendance today / Kaun se teachers absent hain?\n"
        "• Class 5 student attendance today\n• Management summary\n"
        "Answers are based on the active academic session and recorded data. No external AI is used.")
ROMAN = dict(zip("i ii iii iv v vi vii viii ix x xi xii".split(),range(1,13)))
PROJ = {"adm_code":1,"class":1,"sec":1,"section":1,"gender":1,"admission_type":1}
FEE_PROJ = {**PROJ,"fee_heads":1,"transport_monthly_due":1,"discount":1,
            "total_fee":1,"previous_pending_fee":1,"fee_payments":1}
PAY_PROJ = {**PROJ,"fee_payments":1}


class QueryError(ValueError):
    pass


def normalize(q):
    q=unicodedata.normalize("NFKC",q).lower()
    q=q.translate(str.maketrans("०१२३४५६७८९","0123456789"))
    # Curated Hindi/Hinglish synonyms, not general translation.
    phrases={"आज":"today","कल":"yesterday","इस महीने":"this month","पिछले महीने":"last month",
             "बकाया":"pending","बाकी":"pending","क्लास":"class","कक्षा":"class","सेक्शन":"section","फीस":"fee","फ़ीस":"fee",
             "जमा":"collection","कलेक्शन":"collection","कलेक्ट":"collection","कितने":"how many","कितनी":"how much","कितना":"how much",
             "बच्चे":"students","बच्चों":"students","विद्यार्थी":"students","विद्यार्थियों":"students","स्टूडेंट्स":"students","स्टूडेंट":"student","छात्र":"students","लड़के":"boys","लड़कियां":"girls","लड़कियाँ":"girls",
             "शिक्षक":"teachers","टीचर्स":"teachers","टीचर":"teachers","स्टाफ":"staff","उपस्थिति":"attendance","अटेंडेंस":"attendance","अटेंडन्स":"attendance",
             "अनुपस्थित":"absent","एब्सेंट":"absent","एबसेंट":"absent","उपस्थित":"present","प्रेजेंट":"present","नई एडमिशन":"new admissions",
             "अप्रैल":"april","मई":"may","जून":"june","जुलाई":"july","अगस्त":"august",
             "सितंबर":"september","अक्टूबर":"october","नवंबर":"november","दिसंबर":"december",
             "जनवरी":"january","फरवरी":"february","मार्च":"march","नवम्बर":"november","दिसम्बर":"december","सितम्बर":"september","पेंडिंग":"pending","टोटल":"total","बैलेंस":"balance","डिफॉल्टर":"defaulter","डिफाल्टर":"defaulter","नर्सरी":"nursery","एलकेजी":"lkg","यूकेजी":"ukg"}
    for a,b in sorted(phrases.items(),key=lambda x:-len(x[0])):q=q.replace(a," "+b+" ")
    for a,b in [(r"\b(aaj|aj)\b","today"),(r"\b(kal|yesterday)\b","yesterday"),
                (r"\b(is|iss|current)\s+mahi?ne\b","this month"),
                (r"\b(pichle|pichhle|last)\s+mahi?ne\b","last month"),
                (r"\b(baki|baaki|bakaya|bacha hua)\b","pending"),
                (r"\b(kaksha|klass)\b","class"),(r"\b(bache|bacche|bachche|bacchon|bachon|bachhe)\b","students"),
                (r"\b(ladke|ladkay)\b","boys"),(r"\b(ladkiyan|ladkiya|ladkiyon)\b","girls"),
                (r"\b(hazri|haziri|hajri|hajiri)\b","attendance"),
                (r"\b(chutti|chhutti)\b","leave"),(r"\b(jama|vasooli|wasooli|collect|collected)\b","collection"),
                (r"\b(kitne|kitna|kitni)\b","how many")]:q=re.sub(a,b,q)
    # Speech recognizers sometimes spell class numbers instead of using digits.
    numbers={"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10,"eleven":11,"twelve":12,
             "एक":1,"दो":2,"तीन":3,"चार":4,"पांच":5,"पाँच":5,"छह":6,"छः":6,"सात":7,"आठ":8,"नौ":9,"दस":10,"ग्यारह":11,"बारह":12,
             "वन":1,"टू":2,"थ्री":3,"फोर":4,"फाइव":5,"सिक्स":6,"सेवन":7,"एट":8,"नाइन":9,"टेन":10}
    q=re.sub(r"\bclass\s+("+"|".join(sorted(numbers,key=len,reverse=True))+r")(?=\s|[,.?!]|$)",lambda m:"class "+str(numbers[m[1]]),q)
    return " ".join(q.replace("’","'").split())


def canon_class(value):
    v=str(value or "").lower().strip()
    v=re.sub(r"^class\s*","",v)
    v=re.sub(r"\s+","",v)
    n=re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?",v)
    if n and 1<=int(n[1])<=12:return str(int(n[1]))
    if v in ROMAN:return str(ROMAN[v])
    return {"nur":"nursery","nursery":"nursery","pre-nursery":"prenursery",
            "prenursery":"prenursery","lkg":"lkg","ukg":"ukg","kg":"kg"}.get(v,v)


def class_filter(q):
    if re.search(r"\b(?:class|classes)\s+\S+\s+(?:to|through|se)\s+\S+",q):
        raise QueryError("Please ask for one class at a time, or ask class-wise strength.")
    m=re.search(r"\bclass\s*[-:]?\s*(\d{1,2}(?:st|nd|rd|th)?|[ivx]+|pre[- ]?nursery|nursery|nur|lkg|ukg|kg)\b",q)
    if not m:m=re.search(r"\b(\d{1,2}(?:st|nd|rd|th)?|nursery|lkg|ukg|kg)\s+class\b",q)
    c=canon_class(m[1]) if m else None
    if c and c not in set(map(str,range(1,13)))|{"nursery","prenursery","lkg","ukg","kg"}:
        raise QueryError("Class is not recognized.")
    if not c and re.search(r"\bclass\s+\d+",q):raise QueryError("Please select class 1–12 or Nursery/LKG/UKG.")
    if not c and re.search(r"\bclass\s+([a-z0-9]+)",q) and not re.search(r"\bclass\s+(?:wise|strength|students|attendance|fee|collection|report)\b",q):
        raise QueryError("Class is not recognized. Try Class 5 or Class Nursery.")
    if len(re.findall(r"\bclass\s*\d+",q))>1:raise QueryError("Please select one class.")
    sec=re.search(r"\b(?:section|sec)\s*[-:]?\s*([a-z0-9]{1,8})\b",q)
    suffix=re.search(r"\bclass\s*\d+(?:st|nd|rd|th)?\s*-\s*([a-z])\b",q)
    return c,(sec[1].upper() if sec else suffix[1].upper() if suffix else None)


def section(s):return str(s.get("sec") or s.get("section") or "").upper().strip()
def label(c,sec):return ("Class "+c.upper() if c else "All classes")+(" · Section "+sec if sec else "")
def amount(paise):return f"₹{paise/100:,.2f}"
def integer(v):
    if not isinstance(v,int) or isinstance(v,bool) or v<0:raise ValueError("Invalid integer-paise amount")
    return v


def roster(scope,c=None,sec=None,projection=PROJ):
    from fee_entry import col
    data=list(col.find(scope,projection).limit(MAX_STUDENTS+1))
    if len(data)>MAX_STUDENTS:raise QueryError("Roster too large for this assistant. Please use the detailed report.")
    rows=[s for s in data if (c is None or canon_class(s.get("class"))==c) and (sec is None or section(s)==sec)]
    codes=[str(s.get("adm_code") or "").strip() for s in rows]
    if any(not x for x in codes) or len(set(codes))!=len(codes):
        raise QueryError("Missing or duplicate admission codes in the active roster. Please check the student report.")
    return rows


def session_dates(scope):
    year=int(scope["academic_session"].split("-")[0])
    return date(year,4,1),date(year+1,4,1)


def month_floor(d):return d.replace(day=1)
def next_month(d):return (d.replace(day=28)+timedelta(days=4)).replace(day=1)
def named_months(q):return [m for m in CAL if re.search(r"\b"+m.lower()+r"\b",q)]


def receipt_period(q,today,scope):
    months=named_months(q)
    years=re.findall(r"\b20\d{2}\b",q)
    if len(months)>1 or len(set(years))>1 or re.search(r"\b(compare|versus|vs|week|between|from|last year|previous year|this year|financial year)\b",q):
        raise QueryError("Please ask for one receipt period: today, yesterday, this month, last month or a named month/year.")
    if months:
        a=date(int(years[0]) if years else today.year,CAL.index(months[0])+1,1)
        return a,next_month(a),a.strftime("%B %Y")
    if years:raise QueryError("Specify a month along with the year.")
    if "last month" in q or "previous month" in q:
        a=month_floor(month_floor(today)-timedelta(days=1))
        return a,next_month(a),a.strftime("%B %Y")
    if "this month" in q or "monthly" in q:
        return month_floor(today),today+timedelta(days=1),today.strftime("%B %Y")+" to date"
    if "session" in q or "annual" in q or "all receipts" in q:
        # All recorded payment dates (including advance payments before the session).
        return None,None,"All recorded receipts in active session"
    if "yesterday" in q:
        a=today-timedelta(days=1);return a,today,a.isoformat()
    return today,today+timedelta(days=1),today.isoformat()


def payment_day(t):
    v=t.get("date_ist")
    if isinstance(v,str):
        try:
            d=datetime.fromisoformat(v.replace("Z","+00:00"))
            return (d.astimezone(IST) if d.tzinfo else d).date()
        except ValueError:pass
    d=t.get("date_utc")
    if isinstance(d,datetime):return (d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d).astimezone(IST).date()
    d=t.get("date")
    if isinstance(d,datetime):return (d.astimezone(IST) if d.tzinfo else d).date()
    if isinstance(d,str):
        try:return date.fromisoformat(d[:10])
        except ValueError:pass
    raise ValueError("Invalid receipt date")


def collection(q,today,scope,students,group):
    a,b,period=receipt_period(q,today,scope)
    totals=Counter();fee=late=n=bad=0
    for s in students:
        for t in s.get("fee_payments",[]):
            if t.get("is_cancelled") or str(t.get("status","")).lower() in ("cancelled","canceled","void","reversed"):continue
            try:
                d=payment_day(t)
                if a and not a<=d<b:continue
                f,l=integer(t["paid"]),integer(t.get("late",0))
            except (ValueError,TypeError,KeyError,OverflowError):
                bad+=1;continue
            mode=str(t.get("mode","Other")).strip().lower()
            key={"cash":"Cash","online":"Online / UPI","upi":"Online / UPI","cheque":"Cheque","razorpay":"Online / UPI"}.get(mode,"Other")
            totals[key]+=f+l;fee+=f;late+=l;n+=1
    lines=[f"Net received: {amount(fee+late)}",f"Fee: {amount(fee)} · Late fee: {amount(late)}",
           f"Cash: {amount(totals['Cash'])}",f"Online / UPI: {amount(totals['Online / UPI'])}",
           f"Cheque: {amount(totals['Cheque'])}",f"Other: {amount(totals['Other'])}",f"Active receipts: {n}"]
    if bad:lines.append(f"⚠ {bad} invalid-date/amount receipt(s) excluded; verify Daily Report.")
    return result("Fee collection · "+period,lines,scope,group,"Active student-session receipts; excludes cancelled receipts; receipt dates in IST.")


def pending(q,today,scope,students,group):
    from fee_entry import ledger
    months=named_months(q); start,end=session_dates(scope)
    if len(months)>1:raise QueryError("Select only one fee month, or ask annual pending fee.")
    if re.search(r"\b20\d{2}\b",q):
        raise QueryError("Pending reports use the active academic session. Ask a month without a year.")
    if months:month=months[0]
    elif "last month" in q or "previous month" in q:
        d=month_floor(today)-timedelta(days=1)
        if not start<=d<end:raise QueryError("Last month is outside the active academic session. Specify the fee month.")
        month=CAL[d.month-1]
    elif "this month" in q or "monthly" in q or "today" in q or "defaulter" in q or "overdue" in q:
        if not start<=today<end:raise QueryError("Today's month is outside the active academic session. Specify a fee month, e.g. Class 5 pending fee April.")
        month=CAL[today.month-1]
    else:month=None
    if "yesterday" in q or ("today" in q and not start<=today<end):
        raise QueryError("Pending fee is a current ledger balance, not a historical daily report. Specify a fee month.")
    annual=previous=session_prev=selected=earlier=with_due=bad=0
    for s in students:
        try:
            rows=ledger(s)
            values={m:sum(integer(v) for v in rows[m].values()) for m in ["Previous Pending"]+MONTHS}
            annual+=sum(values.values());session_prev+=values["Previous Pending"]
            if month:
                selected+=values[month];earlier+=sum(values[m] for m in MONTHS[:MONTHS.index(month)])
                with_due+=int(values[month]>0)
            else:with_due+=int(sum(values.values())>0)
        except (ValueError,ArithmeticError,TypeError,KeyError,AttributeError):
            bad+=1
    if month:
        mi=MONTHS.index(month); due_date=date(start.year+(mi>=9),CAL.index(month)+1,10)
        title=f"{month} fee outstanding"
        lines=[f"Selected month balance: {amount(selected)}",f"Earlier months balance: {amount(earlier)}",
               f"Previous session balance: {amount(session_prev)}",f"Combined outstanding through {month}: {amount(selected+earlier+session_prev)}",
               f"Students with selected month balance: {with_due}"]
        if "defaulter" in q or "overdue" in q:
            lines.append("Selected month is past the 10th; the count is students with unpaid selected-month balances." if today>due_date else "Selected month is not past the 10th yet; these are outstanding balances, not overdue defaulters.")
    else:
        title="Annual scheduled outstanding";lines=[f"Total balance: {amount(annual)}",f"Previous session included: {amount(session_prev)}",f"Students with any balance: {with_due}","Includes future scheduled months; not all amounts are overdue."]
    if bad:lines.append(f"⚠ {bad} invalid ledger(s) excluded. Totals are incomplete; reconcile Fee Entry.")
    return result(title,lines,scope,group,"Current Fee Entry ledger, including discounts and allocations; excludes late fines.")


def result(title,lines,scope,group,source):
    return {"title":title,"lines":lines,"context":f"{scope['academic_session']} · {group}","source":source}


def student_counts(q,scope,students,group):
    def count(rows):
        g=Counter(str(x.get("gender","")).lower().strip() for x in rows)
        b=g["male"]+g["boy"];a=g["female"]+g["girl"]
        return len(rows),b,a,len(rows)-a-b
    if re.search(r"\bclass[- ]wise\b",q) or "class-wise" in q:
        groups=defaultdict(list)
        for s in students:groups[(canon_class(s.get("class")),section(s))].append(s)
        def order(x):
            c,sec=x
            return (int(c) if c.isdigit() else {"prenursery":-3,"nursery":-2,"lkg":-1,"kg":0,"ukg":0}.get(c,99),sec)
        lines=[f"Class {c.upper() or '?'} {sec}: {n} | Boys {b} | Girls {g} | Other {o}" for c,sec in sorted(groups,key=order) for n,b,g,o in [count(groups[c,sec])]]
        return result("Class-wise strength",lines or ["No active students."],scope,group,"Active student roster.")
    n,b,g,o=count(students)
    if "admission" in q and "new" in q:
        n=sum(str(s.get("admission_type","")).strip().lower()=="new" for s in students)
        return result("New admissions",[f"New admissions: {n}","Count of active students marked New in this session."],scope,group,"Active student roster.")
    return result("Student strength",[f"Total students: {n}",f"Boys: {b}",f"Girls: {g}",f"Other / unspecified: {o}"],scope,group,"Active student roster.")


def staff_roster(scope,day,teacher_only=False):
    sid=scope["school_id"]; ids=[sid,"SCH001"] if sid=="SCHOOL001" else [sid]
    q={"school_id":{"$in":ids},"status":{"$ne":"Inactive"}}
    roster=list(teachers_collection.find(q,{"name":1,"teacher_name":1,"type":1,"joining_date":1}))
    roster=[r for r in roster if not r.get("joining_date") or str(r["joining_date"])[:10]<=day.isoformat()]
    if teacher_only:roster=[r for r in roster if str(r.get("type","")).strip().lower()=="teacher"]
    return roster


def attendance_report(q,today,scope,students,c,sec,staff):
    if named_months(q) or re.search(r"\b(month|week|year|before|between)\b",q):
        raise QueryError("Attendance supports today or yesterday in this release. Use the monthly Attendance Report for historical analysis.")
    day=today-timedelta(days=1) if "yesterday" in q else today
    aliases={"p":"P","present":"P","a":"A","absent":"A","l":"L","leave":"L","hd":"HD","half day":"HD","h":"H","holiday":"H"}
    teacher_only=bool(re.search(r"\bteachers?\b",q)) and not re.search(r"\bstaff\b",q)
    if staff:
        aliases.update({"cl":"L","sl":"L","lwp":"L","casual leave":"L","sick leave":"L","leave without pay":"L"})
        if c or sec:raise QueryError("Staff attendance is school-wide; class filters are for student attendance.")
        rows=staff_roster(scope,day,teacher_only)
        roster={str(x["_id"]):x.get("name") or x.get("teacher_name") or "Name unavailable" for x in rows}
        records=teachers_collection.database["staff_attendance"].find({"school_id":scope["school_id"],"date":day.isoformat()},{"staff_id":1,"status":1})
        field="staff_id";group="Teachers" if teacher_only else "Staff and teachers"
    else:
        roster={str(x["adm_code"]):"" for x in students}
        records=master_collection.database["attendance"].find({"school_id":scope["school_id"],"date":day.isoformat(),"$or":[{"academic_session":scope["academic_session"]},{"academic_session":{"$exists":False}}]},{"adm_code":1,"status":1})
        field="adm_code";group=label(c,sec)
    marked={}
    for d in records:
        key=str(d.get(field,"")).strip();status=aliases.get(str(d.get("status","")).strip().lower())
        if key not in roster or not status:continue
        if key in marked and marked[key]!=status:raise QueryError("Conflicting attendance records. Please check the attendance report.")
        marked[key]=status
    count=Counter(marked.values())
    lines=[f"Total roster: {len(roster)}",f"Present: {count['P']} · Absent: {count['A']} · Leave: {count['L']}",
           f"Half day: {count['HD']} · Holiday: {count['H']} · Unmarked: {len(roster)-len(marked)}"]
    if not marked:lines.append("No attendance marked for this roster and date.")
    if staff and re.search(r"\babsent\b",q):
        names=sorted(str(roster[k]) for k,v in marked.items() if v=="A")
        lines+=["Absent list: "+(", ".join(names[:40]) or "None marked absent")]
        if len(names)>40:lines.append("Showing first 40; see Staff Attendance for full list.")
    return result(("Staff" if staff else "Student")+" attendance · "+day.isoformat(),lines,scope,group,"Recorded attendance; unmarked people are not counted as absent.")


def answer(question,attendance=None,today=None):
    from fee_entry import scope as fee_scope
    q=normalize(question);today=today or datetime.now(IST).date()
    scope=fee_scope()
    if re.search(r"\b(delete|remove|update|insert|modify|reset|password|aadhaar|aadhar|bank account|send|export|sql|mongodb|api key)\b",q):
        raise QueryError("Ask Daksh D is read-only and does not expose private credentials or perform actions.")
    if re.search(r"\b(result|exam|marks|merit|payroll|salary|expense|homework|transport|library)\b",q):
        raise QueryError("That module is not connected to Ask Daksh D yet. Use the existing ERP report.")
    if q in ("help","hello","hi","namaste","what can you do"):
        return result("How can I help?",HELP.splitlines(),scope,"School data","Local rule-based assistant.")
    if re.search(r"\bmanagement summary\b|\bschool summary\b",q):
        students=roster(scope,projection=FEE_PROJ)
        fee=collection("today",today,scope,students,"All classes")
        due=pending("annual",today,scope,students,"All classes")
        a=attendance_report("today",today,scope,students,None,None,False)
        st=attendance_report("today",today,scope,students,None,None,True)
        return result("Management summary · "+today.isoformat(),[f"Active students: {len(students)}",fee["lines"][0],due["lines"][0],a["lines"][1],st["lines"][1]]+[v for v in fee["lines"]+due["lines"] if v.startswith("⚠")],scope,"School-wide","Active roster, fee ledger and recorded attendance. Annual outstanding includes future months.")
    if re.search(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b|\b20\d{2}-\d{2,4}\b|\b20\d{2}-\d{2}-\d{2}\b",q):
        raise QueryError("Use today, yesterday, this month, last month, or one named month. Active session is selected in Management.")
    c,sec=class_filter(q)
    group=label(c,sec)
    fee=bool(re.search(r"\b(fees?|collection|receipts?|payment|paid|cash|upi|online|defaulters?|pending|outstanding|overdue|dues?|balance)\b",q))
    att=bool(re.search(r"\b(attendance|present|absent|leave|unmarked)\b",q))
    staff=bool(re.search(r"\b(staff|teachers?|employees?)\b",q))
    if fee and att:raise QueryError("Please ask one report at a time.")
    if fee:
        if staff:raise QueryError("Fee reports are for students, not staff.")
        if re.search(r"\b(pending|outstanding|defaulters?|overdue|dues?|balance)\b",q):
            return pending(q,today,scope,roster(scope,c,sec,FEE_PROJ),group)
        if not re.search(r"\b(collection|received|paid|payment|cash|upi|online|receipts?)\b",q):
            raise QueryError("Specify fee collection or pending fee.")
        return collection(q,today,scope,roster(scope,c,sec,PAY_PROJ),group)
    if att:return attendance_report(q,today,scope,[] if staff else roster(scope,c,sec),c,sec,staff)
    if staff:
        if c or sec:raise QueryError("Ask total staff or total teachers without a class filter.")
        only=bool(re.search(r"\bteachers?\b",q)) and not re.search(r"\bstaff\b",q)
        n=len(staff_roster(scope,today,only))
        return result("Staff strength",[f"Active {'teachers' if only else 'staff and teachers'}: {n}"],scope,"School-wide","Active staff roster as of today.")
    if re.search(r"\b(students?|boys|girls|strength|admissions?)\b|class[- ]wise",q):
        if named_months(q) or re.search(r"\b(yesterday|last month|this month|week)\b",q):
            raise QueryError("Roster counts are for the active session, not a historical date.")
        return student_counts(q,scope,roster(scope,c,sec),group)
    raise QueryError(HELP)


def token():
    return session.setdefault("ask_daksh_csrf",secrets.token_urlsafe(32))


def register_ai(app, attendance):
    @app.context_processor
    def ask_context():return {"ask_daksh_token":token}

    @ai_bp.after_request
    def no_cache(response):
        response.headers["Cache-Control"]="no-store, private"
        return response

    @ai_bp.post("/ask")
    def ask():
        from security_admin import super_admin
        if not super_admin():
            return jsonify(ok=False,answer="Super Admin access required."),403
        expected=session.get("ask_daksh_csrf","");received=request.headers.get("X-Ask-Daksh-CSRF","")
        if not expected or not received.isascii() or not secrets.compare_digest(expected,received):
            return jsonify(ok=False,answer="Session expired. Reload the dashboard."),403
        if not request.is_json or not request.content_length or request.content_length>4096:
            return jsonify(ok=False,answer="Invalid question request."),400
        data=request.get_json(silent=True)
        q=data.get("question") if isinstance(data,dict) else None
        if not isinstance(q,str) or not q.strip() or len(q)>300:
            return jsonify(ok=False,answer="Enter a question of 1–300 characters."),400
        if data.get("mode","data")!="data":
            return jsonify(ok=False,answer="Ask Daksh D uses local data only."),400
        try:
            r=answer(q,attendance)
            return jsonify(ok=True,report=r,answer="\n".join([r["title"],r["context"]]+r["lines"]+[r["source"]]))
        except QueryError as exc:return jsonify(ok=False,answer=str(exc)),400
        except HTTPException as exc:return jsonify(ok=False,answer="Active session or permission unavailable. Check Management settings."),exc.code or 400
        except Exception:
            app.logger.exception("Ask Daksh D report failed")
            return jsonify(ok=False,answer="Unable to retrieve this report. Check the ERP data or try again."),503
    app.register_blueprint(ai_bp,url_prefix="/ai")
