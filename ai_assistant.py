import re
import math
import os
import requests
from datetime import datetime, timedelta, timezone
from flask import Blueprint, request, session, jsonify
from db import master_collection, teachers_collection, tran_collection

ai_bp = Blueprint('ai_bp', __name__)

def money(n):
    return f'₹{n:,.2f}'

MONTH_NAMES = ('january','february','march','april','may','june','july','august','september','october','november','december')

def cancelled(t):
    from dailyreport import is_cancelled
    from fee_entry import transaction_is_cancelled
    return is_cancelled(t) or transaction_is_cancelled(t)

def receipt_paid(t):
    from dailyreport import get_late_fee_paid
    return float(t.get('paid_amount', t.get('amount_paid', t.get('paid', 0))) or 0) + get_late_fee_paid(t)

def monthly_collection(scope, year, month):
    start = datetime(year, month, 1)
    end = datetime(year + (month == 12), month % 12 + 1, 1)
    query = {'$and': [scope, {'$or': [{'date': {'$gte': start, '$lt': end}}, {'date': {'$regex': rf'^\d{{2}}-{month:02d}-{year}$'}}, {'date': {'$regex': f'^{year}-{month:02d}-'}}], 'is_cancelled': {'$ne': True}, 'status': {'$nin': ['Cancelled','Canceled','Void','Reversed']}}]}
    cash = other = 0.0
    count = skipped = 0
    for t in tran_collection.find(query):
        if cancelled(t): continue
        try:
            n = receipt_paid(t)
            if not math.isfinite(n): raise ValueError()
        except (ValueError, TypeError):
            skipped += 1
            continue
        if str(t.get('payment_mode','Cash')).strip().lower() == 'cash': cash += n
        else: other += n
        count += 1
    return cash, other, count, skipped

def detailed_answer(q, scope, today):
    from fee_entry import MONTHS, month_detail, money as number
    from collections import defaultdict
    school = session.get('school_id') or 'SCHOOL001'
    # All new queries are read-only and use the existing school scope.
    q = re.sub(r'\b(bakaya|baki|baaki)\b', 'pending', q)
    q = re.sub(r'\b(kaksha)\b', 'class', q)
    fee = bool(re.search(r'pending|defaulter|balance|outstanding|\bdue\b|ledger|admission no|adm.code', q))
    att = bool(re.search(r'attendance|haziri|hajiri', q)) and bool(re.search(r'month|mahine|%|below|kam|class|'+ '|'.join(MONTH_NAMES), q))
    exam = bool(re.search(r'\b(result|exam|examination|marks|performance|merit|failed)\b', q))
    summary = bool(re.search(r'management summary|school performance report|monthly school.*report', q))
    if not (fee or att or exam or summary): return None
    if summary:
        return 'Management summary (local)\n' + detailed_answer('pending fee this month',scope,today) + '\n\n' + detailed_answer('attendance this month',scope,today) + '\n\n' + advanced_answer('this month fee collection',scope,today)
    if sum((fee,att,exam)) > 1: return 'Please ask one report at a time.'
    cls = re.search(r'\bclass\s+([a-z0-9]+)(?:\s*-\s*([a-z]))?',q)
    sec = re.search(r'\bsection\s+([a-z0-9]+)',q)
    filters = [scope]
    if cls:
        c = cls[1]; n = re.fullmatch(r'(\d+)(?:st|nd|rd|th)?',c)
        pattern = r'^'+re.escape(n[1])+r'(?:st|nd|rd|th)?$' if n else '^'+re.escape(c)+'$'
        filters.append({'class':{'$regex':pattern,'$options':'i'}})
    section = sec[1] if sec else cls[2] if cls else None
    if section: filters.append({'$or':[{k:{'$regex':'^'+re.escape(section)+'$','$options':'i'}} for k in ('sec','section')]})
    adm = re.search(r'\b(?:admission\s*(?:no\.?|number|code)|adm[ _-]?code|adm)\s*[:#]?\s*([a-z0-9-]+)',q)
    if adm: filters.append({'adm_code':{'$regex':'^'+re.escape(adm[1])+'$','$options':'i'}})
    if 'ledger' in q and not adm: return 'Enter admission number, e.g. Student ledger admission no ADM-0123.'
    months = [m for m in MONTHS if re.search(r'\b'+m.lower()+r'\b',q)]
    if len(months)>1: return 'Please select one month for this report.'
    previous = bool(re.search(r'last month|previous month|pichle mahine',q))
    default = today.replace(day=1)-timedelta(days=1) if previous else today
    month = months[0] if months else MONTH_NAMES[default.month-1].title()
    year_match = re.search(r'\b(20\d{2})\b',q)
    year = int(year_match[1]) if year_match else default.year
    if fee and year_match: return 'Fee records use the current April-March session without a verified year field. Ask without a year.'
    students = list(master_collection.find({'$and':filters}))
    if not students: return 'No matching students found.'
    ids = [s.get('adm_code') for s in students if s.get('adm_code')]
    if len(ids)!=len(students) or len(set(ids))!=len(ids): return 'Missing or duplicate admission codes. Please correct student master first.'
    label = ('Class '+cls[1] if cls else 'All classes') + (' / '+section.upper() if section else '')
    if fee:
        tx = defaultdict(list)
        for t in tran_collection.find({'$and':[scope,{'adm_code':{'$in':ids}}]}).sort([('date',1),('_id',1)]):
            if not cancelled(t): tx[t['adm_code']].append(t)
        totals=[0.,0.,0.,0.]; rows=[]; ledger=[]
        for s in students:
            code=s['adm_code']; due={m:month_detail(s,m)['total'] for m in MONTHS}; paid=dict.fromkeys(MONTHS,0.)
            for t in tx[code]:
                md=t.get('month_details') or {}
                if md:
                    for m in MONTHS:
                        if m in md: paid[m]=round(paid[m]+number(md[m].get('paid')),2)
                else:
                    from studledg import get_months
                    remaining=number(t.get('paid_amount',t.get('paid',t.get('amount_paid',0))))
                    for m in get_months(t):
                        part=min(max(remaining,0),max(due[m]-paid[m],0)); paid[m]=round(paid[m]+part,2); remaining=round(remaining-part,2)
            bal={m:round(max(due[m]-paid[m],0),2) for m in MONTHS}
            prev=sum(bal[m] for m in MONTHS[:MONTHS.index(month)])
            for i,v in enumerate((due[month],paid[month],bal[month],prev)): totals[i]+=v
            if bal[month]>0: rows.append((bal[month],f"{code} | {s.get('student_name','')} | {money(bal[month])} | Previous: {money(prev)}"))
            if adm:
                ledger.append(f"{code} | {s.get('student_name','')}\n"+'\n'.join(f'{m}: Due {money(due[m])}, Paid {money(paid[m])}, Balance {money(bal[m])}' for m in MONTHS)+f"\nAnnual scheduled balance: {money(sum(bal.values()))}\nActive receipts: {len(tx[code])}\nReceived incl. late fee: {money(sum(receipt_paid(t) for t in tx[code]))}")
        if adm: return '\n\n'.join(ledger)+'\nPending amounts exclude late fines.'
        out=f'{month} fee analysis | {label} (current session)\nScheduled: {money(totals[0])}\nAllocated fee paid: {money(totals[1])}\nSelected month pending: {money(totals[2])}\nPrevious pending: {money(totals[3])}\nCombined pending: {money(totals[2]+totals[3])}\nStudents with selected month balance: {len(rows)}\nExcludes late fines.'
        if 'defaulter' in q: out+='\n\n'+('\n'.join(v for _,v in sorted(rows,reverse=True)[:30]) or 'No defaulters.')+ ('\nShowing first 30; use report for full list.' if len(rows)>30 else '')
        return out
    if att:
        if re.search(r'staff|teacher',q): return 'Monthly analysis currently supports students only. Use Staff Attendance report.'
        prefix=f'{year:04d}-{MONTH_NAMES.index(month.lower())+1:02d}'
        docs=master_collection.database['attendance'].find({'school_id':school if session.get('school_id') else 'SCH001','date':{'$regex':'^'+prefix+'-'},'adm_code':{'$in':ids}})
        counts=defaultdict(lambda:[0,0,0]); seen=set()
        for d in docs:
            k=(d['adm_code'],d['date']); status=str(d.get('status','')).lower().strip()
            if k in seen: return 'Duplicate attendance records found; verify attendance report.'
            seen.add(k)
            for i,values in enumerate((('p','present'),('a','absent'),('l','leave'))):
                if status in values: counts[d['adm_code']][i]+=1
        threshold=re.search(r'(\d+(?:\.\d+)?)\s*%',q); limit=float(threshold[1]) if threshold else 75
        if not 0<=limit<=100: return 'Attendance threshold must be 0-100%.'
        low=[]; total=[0,0,0]; unmarked=0
        for s in students:
            c=counts[s['adm_code']]; n=sum(c)
            if not n: unmarked+=1; continue
            total=[a+b for a,b in zip(total,c)]; pct=round(c[0]*100/n,1)
            if pct<limit: low.append((pct,f"{s['adm_code']} | {s.get('student_name','')} | {pct}%"))
        return f'Attendance {prefix} | {label}\nPresent: {total[0]} | Absent: {total[1]} | Leave: {total[2]}\nOverall marked attendance: '+(f'{total[0]*100/sum(total):.1f}%' if sum(total) else 'No marked days')+f'\nStudents without P/A/L records: {unmarked}\nBelow {limit:g}%: {len(low)}\n'+ '\n'.join(v for _,v in sorted(low)[:30])+ ('\nShowing first 30.' if len(low)>30 else '')+'\nFormula: P / (P+A+L). Holidays and half days excluded.'
    if not cls: return 'Specify class and exam, e.g. Class 8th result exam Half Yearly.'
    records=defaultdict(list)
    for d in master_collection.database['marks'].find({'school_id':school,'adm_code':{'$in':ids}}): records[d['adm_code']].append(d)
    exams=sorted({str(d['exam']) for ds in records.values() for d in ds if d.get('exam')})
    chosen=[e for e in exams if re.search(r'(?<!\w)'+re.escape(e.lower())+r'(?!\w)',q)]
    if len(chosen)!=1: return 'Specify one exam. Available: '+(', '.join(exams) or 'No exams found.')
    e=chosen[0]; subjects={d['subject'] for ds in records.values() for d in ds if d.get('exam')==e and d.get('subject')}; results=defaultdict(int); weak=defaultdict(list)
    from report_card import get_result
    for s in students:
        marks={}; invalid=False
        for d in records[s['adm_code']]:
            if d.get('exam')!=e or not d.get('subject'): continue
            try:
                a,b=float(d['marks']),float(d['max_marks']); k=d['subject']
                if not math.isfinite(a) or not math.isfinite(b) or not 0<=a<=b or b<=0 or k in marks: raise ValueError()
                marks[k]={'marks':a,'max_marks':b}
            except (ValueError,TypeError,KeyError): invalid=True
        if invalid or not subjects or set(marks)!=subjects: results['INCOMPLETE']+=1; continue
        results[get_result(list(marks.values()))[-1]]+=1
        for k,v in marks.items(): weak[k].append(v['marks']/v['max_marks']*100)
    return f'{label} | {e}\nPASS: {results["PASS"]}\nFAIL: {results["FAIL"]}\nINCOMPLETE: {results["INCOMPLETE"]}\nSubject averages (complete records only):\n'+'\n'.join(f'{k}: {sum(v)/len(v):.1f}%' for k,v in sorted(weak.items(),key=lambda x:sum(x[1])/len(x[1])))+'\nPass rule: overall 40%, as in Report Card.'


def advanced_answer(q, scope, today):
    report = detailed_answer(q, scope, today)
    if report is not None: return report
    months = [MONTH_NAMES.index(m.group())+1 for m in re.finditer(r'\b(?:'+'|'.join(MONTH_NAMES)+r')\b', q)]
    if re.search(r'fee|collection|received|payment', q) and (months or re.search(r'this month|current month|last month|previous month|is mahine|pichle mahine', q)):
        if re.search(r'\bclass\b|section|student|admission|\badm\b|week|yesterday|\btoday\b|\bkal\b', q):
            return 'Monthly collection currently supports school-wide totals only.'
        years = re.findall(r'\b(?:19|20)\d{2}\b', q)
        if len(set(years)) > 1: return 'Please compare months within one calendar year at a time.'
        year = int(years[0]) if years else today.year
        periods = [(year,m) for m in dict.fromkeys(months)]
        if not periods:
            previous = bool(re.search(r'last month|previous month|pichle mahine', q))
            periods = [(today.year-(previous and today.month==1), (today.month-2)%12+1 if previous else today.month)]
        if len(periods)>2: return 'Please request at most two months at a time.'
        if re.search(r'compare|comparison|versus|\bvs\b', q) and len(periods)!=2: return 'Specify two months, for example October and November collection compare.'
        rows = []; totals = []
        for y,m in periods:
            cash, other, count, skipped = monthly_collection(scope,y,m)
            totals.append(cash+other)
            rows.append(f'{MONTH_NAMES[m-1].title()} {y} (receipt date)\nCash: {money(cash)}\nOnline / non-cash: {money(other)}\nTotal: {money(cash+other)}\nTransactions: {count}' + (f'\nWarning: {skipped} invalid amounts excluded.' if skipped else ''))
        if len(totals)==2: rows.append(f'Second month minus first: {money(totals[1]-totals[0])}')
        return '\n\n'.join(rows)
    if re.search(r'class.wise|class wise', q) and re.search(r'boys|girls|gender|male|female', q) and not re.search(r'fee|attendance|marks', q):
        counts = {}
        for s in master_collection.find(scope, {'class':1,'class_id':1,'section':1,'sec':1,'sec_id':1,'gender':1}):
            k = (str(s.get('class') or s.get('class_id') or 'Unknown'),str(s.get('section') or s.get('sec') or s.get('sec_id') or ''))
            v = counts.setdefault(k,[0,0,0]); g = str(s.get('gender','')).strip().lower(); v[0 if g=='male' else 1 if g=='female' else 2]+=1
        return 'Class / section gender breakdown\n' + ('\n'.join(f'{c} {s}: Boys {v[0]}, Girls {v[1]}, Other {v[2]}, Total {sum(v)}' for (c,s),v in sorted(counts.items())) or 'No students found.')
    return None

def answer(q, attendance):
    q = q.lower().strip()
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    school = session.get('school_id', 'SCHOOL001')
    # Legacy records without school_id belong to the default single-school database.
    scope = {'$or': [{'school_id': {'$in': ['SCHOOL001', 'SCH001']}}, {'school_id': {'$exists': False}}]} if school in ('SCHOOL001','SCH001') else {'school_id': school}
    advanced = advanced_answer(q, scope, today)
    if advanced is not None: return advanced
    if re.search(r'fee|collection|fees|cash|online|fees? kitni', q):
        if re.search(r'pending|due|defaulter|month|yesterday|kal|november|december|april|may|june|july|august|september|october|january|february|march|class|last|previous|week|year|total fee|balance|baki', q):
            return 'Only today’s overall fee collection is supported in this version. Try: Today fee collection.'
        start = datetime.combine(today, datetime.min.time())
        end = start + timedelta(days=1)
        query = {'$and': [scope, {'$or': [{'date': {'$gte': start, '$lt': end}}, {'date': today.strftime('%d-%m-%Y')}, {'date': {'$regex': '^' + today.isoformat()}}], 'is_cancelled': {'$ne': True}, 'status': {'$nin': ['Cancelled', 'Canceled', 'Void', 'Reversed']}}]}
        cash = online = 0.0
        for t in tran_collection.find(query):
            if cancelled(t): continue
            try:
                value = receipt_paid(t)
                if not math.isfinite(value): continue
            except (ValueError, TypeError): continue
            if str(t.get('payment_mode','Cash')).strip().lower() == 'cash': cash += value
            else: online += value
        return f'Today’s fee collection ({today:%d-%m-%Y})\nCash: {money(cash)}\nOnline / non-cash: {money(online)}\nTotal: {money(cash+online)}'
    if 'attendance' in q or 'present' in q or 'absent' in q:
        if re.search(r'kal|yesterday|month|week|class|last|previous', q): return 'Only today’s overall attendance is supported.'
        student, staff = attendance(today)
        def fmt(name, d):
            return f'{name}\nTotal: {d["total"]}\nPresent: {d["P"]}\nAbsent: {d["A"]}\nLeave: {d["L"]}\nHalf day: {d["HD"]}\nHoliday: {d["H"]}\nUnmarked: {d["unmarked"]}'
        if 'staff' in q or 'teacher' in q: return fmt('Staff attendance', staff)
        return fmt('Student attendance', student)
    if re.search(r'class|strength', q):
        counts = {}
        for s in master_collection.find(scope, {'class':1,'class_id':1,'section':1,'sec':1,'sec_id':1}):
            cls = str(s.get('class') or s.get('class_id') or 'Unknown')
            sec = str(s.get('section') or s.get('sec') or s.get('sec_id') or '')
            key = (cls, sec)
            counts[key] = counts.get(key, 0) + 1
        return 'Class-wise student strength\n' + ('\n'.join(f'{c} {s}: {n}' for (c,s),n in sorted(counts.items())) or 'No students found.')
    if re.search(r'teacher|staff|employee', q):
        return f'Total teachers and staff records: {teachers_collection.count_documents(scope)}'
    if re.search(r'student|boys|girls|male|female|bach|ladk', q):
        total = master_collection.count_documents(scope)
        boys = master_collection.count_documents({'$and':[scope, {'gender':{'$regex':'^male$','$options':'i'}}]})
        girls = master_collection.count_documents({'$and':[scope, {'gender':{'$regex':'^female$','$options':'i'}}]})
        return f'Total students: {total}\nBoys: {boys}\nGirls: {girls}\nOther / unspecified: {total-boys-girls}'
    return 'Try: Today fee collection, Total students, Class-wise strength, Total staff, Student attendance, or Staff attendance.'

def generate_draft(q):
    key = os.getenv('GEMINI_API_KEY', '').strip()
    model = os.getenv('GEMINI_MODEL', 'gemini-3.5-flash-lite').strip()
    if not key:
        return 'Generative AI is not configured. Set GEMINI_API_KEY. School data queries still work.'
    # Only generic drafting prompts are sent; never attach database records.
    if re.search(r'\d{5,}|@|aadhaar|aadhar|password|admission code|student name|phone number', q, re.I):
        return 'Please remove personal details and use placeholders before generating a draft.'
    if not re.fullmatch(r'[A-Za-z0-9._-]+', model):
        return 'Invalid GEMINI_MODEL configuration.'
    try:
        r = requests.post(
            f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',
            headers={'x-goog-api-key': key},
            json={'systemInstruction': {'parts': [{'text': 'Draft school notices, circulars and generic fee reminders only. Match the requested language. Use placeholders for names, dates and amounts not supplied. Never claim to access school records or send messages. Decline unrelated requests.'}]}, 'contents': [{'parts': [{'text': q}]}], 'generationConfig': {'maxOutputTokens': 1500}}, timeout=20)
        if not r.ok:
            return f'AI service unavailable (HTTP {r.status_code}). Check API key, model or quota.'
        parts = r.json().get('candidates', [{}])[0].get('content', {}).get('parts', [])
        result = '\n'.join(x.get('text', '') for x in parts if not x.get('thought'))
        return ('AI draft - review before sending:\n\n' + result) if result else 'No draft returned. Try again.'
    except (requests.RequestException, ValueError, IndexError, TypeError):
        return 'AI service unavailable. Please retry later.'


def register_ai(app, attendance):
    @ai_bp.post('/ask')
    def ask():
        if not session.get('user') or session.get('role') != 'admin':
            return jsonify(answer='Admin access required.'), 403
        data = request.get_json(silent=True)
        q = data.get('question') if isinstance(data, dict) else None
        if not isinstance(q, str) or not q.strip() or len(q)>300:
            return jsonify(answer='Enter a question of up to 300 characters.'), 400
        try:
            if data.get('mode') == 'draft':
                return jsonify(answer=generate_draft(q))
            return jsonify(answer=answer(q, attendance))
        except Exception:
            app.logger.exception('Assistant query failed')
            return jsonify(answer='Unable to retrieve data. Please try again.'), 503
    app.register_blueprint(ai_bp, url_prefix='/ai')
