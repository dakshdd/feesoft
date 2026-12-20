import secrets, hashlib, re
from exam_config import config, maximum as configured_maximum
from datetime import datetime, timedelta, timezone, date
from flask import Blueprint, request, jsonify, abort
from werkzeug.security import check_password_hash
from db import users_collection, master_collection, get_school
from pymongo.errors import PyMongoError
from werkzeug.exceptions import HTTPException

mobile_staff_bp = Blueprint('mobile_staff', __name__, url_prefix='/api/mobile/staff')
IST = timezone(timedelta(hours=5, minutes=30))

def db(): return master_collection.database

# Mobile modules map to existing database grants. Ordinary Admin receives only
# explicit authorised read modules; the existing owner keeps all operations.
# Never map a read-only web grant to unrestricted mobile writes.
ADMIN_MODULES={
    'daily':'dailyreport_bp','monthly':'dailyreport_bp','defaulters':'defaulter_bp',
    'ledger':'studledg_bp','students':'student_crud_bp','attendance':'attendance_bp',
    'staff':'attendance_bp','report':'report_card_bp','result':'report_card_bp',
    'merit':'report_card_bp','homework':'homework_bp','notice':'school_communication',
    'circular':'school_communication','chat':'school_communication','transport':'transport_bp'
}
TEACHER_MODULES=('students','attendance','attendance_report','marks','report','homework','notice','circular','chat')

def module_access(p):
    from security_admin import allowed as grant, is_super
    role=p['role'];sid=p['school_id'];username=p['username']
    def has(key,action='view'):return bool(grant(role,sid,username,key,action))
    out={}
    if role=='admin':
        owner=is_super(role,username)
        for name,key in ADMIN_MODULES.items():
            if has(key):
                # Only owner previously had Admin mobile write access.
                out[name]={'view':True,'add':bool(owner and name in ('notice','circular','chat')),'edit':False,'delete':False}
    else:
        for name in TEACHER_MODULES:
            if has(name):
                actions={'view':True,'add':False,'edit':False,'delete':False}
                if name in ('attendance','marks'):
                    actions['add']=actions['edit']=has(name,'add') and has(name,'edit')
                elif name=='homework':
                    for action in ('add','edit','delete'):actions[action]=has(name,action)
                elif name=='chat':actions['add']=has(name,'add')
                out[name]=actions
    return out

def public_profile(p):
    return dict(p)

@mobile_staff_bp.errorhandler(HTTPException)
def mobile_error(error):
    messages={400:'Invalid input. Check the selected values.',401:'Session expired. Please sign in again.',
              403:'Permission not granted. Contact school administrator.',404:'Record not found.',
              409:'School session is unavailable or changed. Refresh and sign in again.'}
    return jsonify(success=False,message=messages.get(error.code,'Request failed')),error.code

@mobile_staff_bp.errorhandler(PyMongoError)
def mobile_db_error(error):
    return jsonify(success=False,message='Database temporarily unavailable. Please retry.'),503

def profile(u):
    school = u.get('school_id') or 'SCHOOL001'
    configs = list(db().academic_sessions.find({'school_id':school,'status':'Active'}).limit(2))
    if len(configs)!=1 or not isinstance(configs[0].get('start_year'),int) or configs[0]['start_year']<2027 or configs[0].get('session_name')!=f"{configs[0]['start_year']}-{configs[0]['start_year']+1}": abort(409)
    return dict(role=u['role'], name=u.get('teacher_name') or u['username'], school_id=school, school_name=get_school(school).get('school_name','School'), academic_session=configs[0]['session_name'], class_id=str(u.get('class_id','')), section=str(u.get('sec_id','')))

def valid(u):
    from security_admin import account_active
    return account_active(u) and u.get('role') in ('admin','teacher') and (u['role']=='admin' or (u.get('class_id') and u.get('sec_id')))

def digest(t): return hashlib.sha256(t.encode()).hexdigest()

def auth():
    h=request.headers.get('Authorization','')
    if not h.startswith('Bearer ') or len(h)>4096:abort(401)
    key=digest(h[7:]); s=db().mobile_staff_sessions.find_one({'_id':key,'expires':{'$gt':datetime.now(timezone.utc)}})
    if not s:abort(401)
    u=users_collection.find_one({'_id':s['user_id']})
    from security_admin import account_version
    if not valid(u) or u['role']!=s['role'] or account_version(u)!=s['password_version']:abort(401)
    p=profile(u);p['username']=u['username']
    if s.get('school_id') and s['school_id']!=p['school_id']:abort(401)
    p['permissions']=module_access(p)
    return p,key

@mobile_staff_bp.after_request
def no_cache(response):
    response.headers['Cache-Control']='no-store'; return response

@mobile_staff_bp.post('/login')
def login():
    d=request.get_json(silent=True) or {}
    if not isinstance(d,dict): abort(400)
    username=d.get('username'); password=d.get('password'); role=d.get('role')
    if not isinstance(username,str) or not isinstance(password,str) or len(username)>128 or len(password)>512 or role not in ('admin','teacher'): abort(400)
    # Shared database throttle, independent of client IP.
    now=datetime.now(timezone.utc); bucket=now.strftime('%Y%m%d%H')
    from pymongo import ReturnDocument
    count=db().mobile_staff_attempts.find_one_and_update({'_id':digest(username.strip().casefold())+bucket},{'$inc':{'count':1},'$setOnInsert':{'expires':now+timedelta(hours=2)}},upsert=True,return_document=ReturnDocument.AFTER)
    if count['count']>15: return jsonify(success=False,message='Too many attempts. Try again later.'),429
    matches=list(users_collection.find({'username':{'$regex':'^'+re.escape(username.strip())+'$','$options':'i'},'role':role}).limit(2))
    u=matches[0] if len(matches)==1 else None
    if not valid(u) or not check_password_hash(u.get('password_hash',''),password): return jsonify(success=False,message='Invalid login'),401
    from security_admin import account_version, record_login
    p=profile(u);p['username']=u['username'];p['permissions']=module_access(p)
    token=secrets.token_urlsafe(32)
    expires=now+(timedelta(days=30) if d.get('remember_me') is True else timedelta(hours=8))
    db().mobile_staff_sessions.insert_one({'_id':digest(token),'user_id':u['_id'],'role':role,'school_id':p['school_id'],'password_version':account_version(u),'expires':expires})
    record_login(u)
    return jsonify(success=True,token=token,profile=public_profile(p),expires_at=expires.isoformat())

@mobile_staff_bp.post('/logout')
def logout():
    p,key=auth(); db().mobile_staff_sessions.delete_one({'_id':key}); return jsonify(success=True)

@mobile_staff_bp.get('/dashboard')
def dashboard():
    p,_=auth();q={k:p[k] for k in ('school_id','academic_session')};q['status']='Active'
    if p['role']=='teacher':q.update({'class':p['class_id'],'sec':p['section']})
    access=p['permissions']
    student_view='students' in access
    daily='daily' in access
    projection={'adm_code':1,'student_name':1,'class':1,'sec':1}
    if daily:projection['fee_payments']=1
    students=list(db().student_sessions.find(q,projection)) if student_view or daily else []
    out={'profile':public_profile(p),'permissions':access,'total_students':len(students) if student_view else 0,
         'students':[{k:str(s.get(k,'')) for k in ('adm_code','student_name','class','sec')} for s in students] if student_view else []}
    if daily:
        day=request.args.get('date',datetime.now(IST).date().isoformat())
        try:date.fromisoformat(day)
        except ValueError:abort(400)
        modes=dict.fromkeys(['Cash','Online','Cheque','UPI'],0);rows=[]
        for student in students:
            for t in student.get('fee_payments',[]):
                if t.get('is_cancelled') or str(t.get('status','')).lower() in ('cancelled','canceled','void','reversed'):continue
                dt=t.get('date')
                if not isinstance(dt,datetime) or dt.date().isoformat()!=day:continue
                amount=t['paid']+t['late'];mode=t.get('mode','Other');modes[mode]=modes.get(mode,0)+amount
                rows.append(dict(receipt=t.get('receipt_no',''),student=student.get('student_name',''),mode=mode,amount=amount/100))
        out.update(date=day,collection={k:v/100 for k,v in modes.items()},total=sum(modes.values())/100,receipts=rows)
    return jsonify(success=True,**out)

@mobile_staff_bp.route('/module/<name>', methods=['GET','POST'])
def module(name):
    from bson import ObjectId
    from fee_entry import ledger, MONTHS
    import math
    p,_=auth(); admin=p['role']=='admin'
    access=p['permissions'].get(name,{})
    # "daily" is delivered by dashboard, never a generic module endpoint.
    if name=='daily' or not access.get('view'):abort(403)
    def check(action='view'):
        if not access.get(action):abort(403)
    if request.method=='POST':
        payload=request.get_json(silent=True)
        if not isinstance(payload,dict):abort(400)
        if name in ('attendance','marks') and not admin:check('add');check('edit')
        elif name=='homework' and not admin:check('delete' if payload.get('action')=='delete' else 'edit' if payload.get('id') else 'add')
        elif name=='chat' or (admin and name in ('notice','circular')):check('add')
        else:abort(403)
    if name in ('result','merit'): from report_card import get_result
    if name=='transport': from transport import schedule
    scope={k:p[k] for k in ('school_id','academic_session')}; q=dict(scope,status='Active')
    d=request.get_json(silent=True) if request.method=='POST' else request.args
    if not hasattr(d,'get'): abort(400)
    def val(k,default='',limit=200):
        v=d.get(k,default)
        if not isinstance(v,str) or len(v)>limit: abort(400)
        return v.strip()
    cls=val('class') if admin else p['class_id']; sec=val('section') if admin else p['section']
    if cls:q['class']=cls
    if sec:q['sec']=sec
    students=list(db().student_sessions.find(q).sort('student_name',1)); roster={str(s['adm_code']):s for s in students}
    adm=val('admission'); student=roster.get(adm)
    day=val('date',datetime.now(IST).date().isoformat()); month=val('month','April'); exam=val('exam'); subject=val('subject')
    try: date.fromisoformat(day)
    except ValueError: abort(400)
    if month not in MONTHS: abort(400)
    exams_config,subjects_config=config(scope,cls)
    if request.method=='GET':
        if name in ('report','result','merit','marks') and exam not in exams_config:exam=exams_config[0] if exams_config else ''
        if name in ('marks','homework') and subject not in subjects_config:subject=subjects_config[0] if subjects_config else ''
    maximum_config=configured_maximum(scope,cls,exam,subject)
    rows=[]
    def add(title,detail,**extra): rows.append(dict(title=str(title),detail=str(detail),**extra))
    def who(s):return f"{s.get('student_name','')} | {s.get('adm_code','')} | {s.get('class','')} {s.get('sec','')}"
    def require_student():
        if not student:abort(404)
        return student
    needs_student=name in ('ledger','report','chat','marks') or (name=='attendance' and not admin)
    roster_items=[dict(admission=a,name=who(s)) for a,s in roster.items()] if needs_student or name=='students' else []
    def result():
        return jsonify(success=True,rows=rows,exams=exams_config,subjects=subjects_config,maximum=maximum_config,
                       selected_exam=exam,selected_subject=subject,students=roster_items,permissions=access)
    if request.method=='GET' and needs_student and not adm:return result()
    if request.method=='GET' and needs_student and adm and not student:abort(404)
    if request.method=='POST':
        if name=='attendance' and not admin:
            s=require_student(); status=val('status')
            if status not in ('P','A','L'):abort(400)
            db().attendance.update_one(dict(scope,date=day,adm_code=adm),{'$set':dict(scope,date=day,adm_code=adm,student_name=s['student_name'],**{'class':cls,'section':sec,'status':status})},upsert=True)
        elif name=='marks' and not admin:
            s=require_student()
            try: marks=float(val('marks')); maximum=maximum_config
            except ValueError:abort(400)
            if exam not in exams_config or subject not in subjects_config or not math.isfinite(marks) or not math.isfinite(maximum) or not 0<=marks<=maximum or maximum<=0:abort(400)
            db().marks.update_one(dict(scope,adm_code=adm,exam=exam,subject=subject),{'$set':dict(scope,adm_code=adm,exam=exam,subject=subject,marks=marks,max_marks=maximum,student_name=s['student_name'],**{'class':cls,'section':sec,'teacher_name':p['name'],'updated_at':datetime.now(IST)})},upsert=True)
        elif name=='homework' and not admin:
            body=val('body',limit=4000); due=val('due_date'); ident=val('id')
            if val('action')=='delete':
                if not ObjectId.is_valid(ident):abort(400)
                if not db().homework.delete_one(dict(scope,_id=ObjectId(ident),**{'class':cls,'section':sec})).deleted_count:abort(404)
                return jsonify(success=True)
            if subject not in subjects_config or not body:abort(400)
            if due:
                try: date.fromisoformat(due)
                except ValueError:abort(400)
            fields=dict(scope,subject=subject,description=body,given_date=day,due_date=due,**{'class':cls,'section':sec})
            if ident:
                if not ObjectId.is_valid(ident):abort(400)
                if not db().homework.update_one(dict(scope,_id=ObjectId(ident),**{'class':cls,'section':sec}),{'$set':fields}).matched_count:abort(404)
            else:db().homework.insert_one(dict(fields,created_at=datetime.now(IST)))
        elif name in ('notice','circular') and admin:
            title=val('title',limit=150); body=val('body',limit=2000)
            if not title or not body:abort(400)
            db().school_announcements.insert_one(dict(scope,kind=name,title=title,body=body,active=True,created=datetime.now(timezone.utc).isoformat(),**{'class':cls}))
        elif name=='chat':
            s=require_student(); body=val('body',limit=2000)
            if not body:abort(400)
            db().school_messages.insert_one(dict(scope,student_id=str(s['_id']),body=body,sender='school',created=datetime.now(timezone.utc).isoformat(),read=False))
        else:abort(403)
        return jsonify(success=True)
    if name=='students':
        for s in students:add(who(s),'')
    elif name in ('monthly','defaulters','ledger'):
        if name=='ledger':students=[require_student()]
        totals={m:[0,0] for m in MONTHS}
        for s in students:
            try:r=ledger(s)
            except (ValueError,KeyError,TypeError,ArithmeticError):add(who(s),'Ledger error: review fee configuration');continue
            if name=='defaulters':
                prev=sum(r['Previous Pending'].values())+sum(sum(r[m].values()) for m in MONTHS[:MONTHS.index(month)]); selected=sum(r[month].values())
                if prev+selected:add(who(s),f'Previous ₹{prev/100:.2f} | Selected ₹{selected/100:.2f} | Total ₹{(prev+selected)/100:.2f}')
            elif name=='ledger':
                for t in s.get('fee_payments',[]):add(t.get('receipt_no','Receipt'),f"{t.get('date','')} | {t.get('mode','')} | ₹{(t['paid']+t['late'])/100:.2f}"+(' | Cancelled' if t.get('is_cancelled') else ''))
                add('Outstanding',f'₹{sum(sum(x.values()) for x in r.values())/100:.2f}')
            else:
                for m in MONTHS:totals[m][1]+=sum(r[m].values())
                for t in s.get('fee_payments',[]):
                    if not t.get('is_cancelled') and str(t.get('status','')).lower() not in ('cancelled','canceled','void','reversed'):
                        for m,h in t['allocation'].items():
                            if m in totals:totals[m][0]+=sum(h.values())
        if name=='monthly':
            for m,(paid,pending) in totals.items():add(m,f'Total ₹{(paid+pending)/100:.2f} | Received ₹{paid/100:.2f} | Pending ₹{pending/100:.2f}')
    elif name in ('attendance','attendance_report'):
        aq=dict(scope,adm_code={'$in':list(roster)})
        aq['date']= {'$regex':'^'+day[:7]} if name=='attendance_report' else day
        records=list(db().attendance.find(aq)); by={str(r['adm_code']):[] for r in records}
        for r in records:by[str(r['adm_code'])].append(r)
        for a,s in roster.items():add(who(s),', '.join(f"{r['date']}: {r['status']}" for r in by.get(a,[])) or 'Unmarked',admission=a)
    elif name=='staff':
        from db import teachers_collection
        for s in teachers_collection.find({'school_id':scope['school_id'],'status':{'$ne':'Inactive'}}):
            r=db().staff_attendance.find_one(dict(school_id=scope['school_id'],date=day,staff_id=str(s['_id']))) or {};add(s.get('name',''),r.get('status','Unmarked'))
    elif name in ('report','result','merit','marks'):
        if name=='report':students=[require_student()]
        mq=dict(scope,adm_code={'$in':[s['adm_code'] for s in students]})
        if exam:mq['exam']=exam
        if name=='marks' and subject:mq['subject']=subject
        docs=list(db().marks.find(mq)); exams=sorted({r['exam'] for r in docs if r.get('exam')})
        if name in ('result','merit') and not exam:return result()
        ranked=[]; subject_cache={}
        for s in students:
            marks=[r for r in docs if r['adm_code']==s['adm_code']]
            if name=='marks':add(who(s),', '.join(f"{r['exam']} {r['subject']}: {r['marks']}/{r['max_marks']}" for r in marks) or 'Not entered',admission=str(s['adm_code']));continue
            if name=='report':
                for r in marks:add(f"{r['exam']} | {r['subject']}",f"{r['marks']}/{r['max_marks']}")
                from exam_result_policy import calculate,expected_subjects
                total,maximum,pct,grade,result=calculate(marks,expected_subjects(db(),scope,s.get('class')))
                add('Final Result',f'{result} | {total}/{maximum}' + (f' | {pct}% | {grade}' if result!='INCOMPLETE' else ''))
                continue
            student_class=str(s.get('class',''))
            if student_class not in subject_cache:
                from exam_result_policy import expected_subjects
                subject_cache[student_class]=expected_subjects(db(),scope,student_class)
            total,maximum,pct,grade,result=get_result(marks,subject_cache[student_class])
            complete=result!='INCOMPLETE'
            ranked.append((pct,who(s),f'{total}/{maximum} | {pct}% | {grade} | {result}' if complete else 'Incomplete',result=='PASS'))
        for pct,title,detail,passed in sorted(ranked,reverse=True):
            if name!='merit' or passed:add(title,detail)
    elif name=='homework':
        hq=dict(scope)
        if cls:hq['class']=cls
        if sec:hq['section']=sec
        for r in db().homework.find(hq).sort('given_date',-1).limit(500):add(r['subject'],f"{r.get('class','')} {r.get('section','')} | {r.get('given_date','')} | Due {r.get('due_date','')}\n{r['description']}",id=str(r['_id']),subject=r.get('subject',''),body=r.get('description',''),date=r.get('given_date',''),due_date=r.get('due_date',''))
    elif name in ('notice','circular'):
        for r in db().school_announcements.find(dict(scope,kind=name,active=True)).sort('created',-1).limit(500):
            if admin or str(r.get('class','')).casefold() in ('','all',cls.casefold()):add(r['title'],r['body'])
    elif name=='chat':
        s=require_student()
        for r in reversed(list(db().school_messages.find(dict(scope,student_id=str(s['_id']))).sort('created',-1).limit(200))):add(r['sender'],r['body'])
    elif name=='transport':
        for s in students:
            a=schedule(s)[month]
            if a['stand'] not in ('','NIL',None):add(who(s),f"Bus {a['bus']} | {a['stand']} | ₹{a['rate']*a['percent']/100:.2f}")
    return result()
