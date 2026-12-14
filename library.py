from flask import Blueprint, request, session, abort, render_template, redirect, url_for
from db import school_db as db, teachers_collection
from fee_entry import scope, cents, IST
from datetime import datetime, date, timedelta
from bson import ObjectId
from pymongo import ReturnDocument
import secrets

library_bp=Blueprint('library_bp',__name__)
PAGES=dict(dashboard='Dashboard',settings='Settings',category='Category Master',book='Book Master',purchase='Book Purchase',issue='Book Issue',return_book='Book Return',renew='Book Renew',lost='Lost / Damaged',stock='Stock Report',issued='Issued Books',overdue='Overdue Books',fine='Fine Report',ledger='Member Ledger')
DEFAULT=dict(student_limit=2,staff_limit=5,student_days=14,staff_days=30,fine=200)
MODES=['Cash','Online','Cheque','UPI']
@library_bp.before_request
def guard():
    if not session.get('user') or session.get('role')!='admin': abort(403)
    if request.method=='POST' and not secrets.compare_digest(session.get('library_csrf','!'),request.form.get('csrf','')): abort(403)

def val(k,required=True):
    s=request.form.get(k,'').strip()
    if len(s)>250 or (required and not s): raise ValueError('Invalid '+k)
    return s

def integer(k,lo,hi):
    n=int(val(k))
    if not lo<=n<=hi: raise ValueError('Invalid '+k)
    return n

def sync(sid):
    # Durable outbox: retry safely after a partial accounting write.
    state=db.library_state.find_one({'_id':sid}) or {}
    for event in state.get('outbox',[]):
        kind=event['kind']; doc=dict(event['doc']); k={x:doc[x] for x in ('school_id','academic_session')}
        coll=db.expenses if kind=='expense' else db.other_income
        if not coll.find_one({'_id':doc['_id']}):
            if kind=='expense':
                h=db.expense_heads.find_one_and_update({**k,'name_key':'library books'},{'$setOnInsert':{**k,'name':'Library Books','name_key':'library books','created_by':doc['created_by'],'created_at_ist':doc['created_at_ist']}},upsert=True,return_document=ReturnDocument.AFTER)
                doc['head_id']=h['_id']; doc['head_name']=h['name']
            seq=db.counters.find_one_and_update({'_id':kind+':'+sid+':'+k['academic_session']},{'$inc':{'seq':1}},upsert=True,return_document=ReturnDocument.AFTER)['seq']
            doc['voucher_no']=('EXP' if kind=='expense' else 'INC')+f'-{seq:05d}'
            coll.update_one({'_id':doc['_id']},{'$setOnInsert':{k:v for k,v in doc.items() if k!='_id'}},upsert=True)
        db.library_state.update_one({'_id':sid},{'$pull':{'outbox':{'doc._id':doc['_id']}},'$inc':{'rev':1}})

@library_bp.route('/<page>',methods=['GET','POST'])
def view(page):
    if page not in PAGES: abort(404)
    k=scope(); sid=k['school_id']; year=k['academic_session']; today=datetime.now(IST).date(); start=date(int(year[:4]),4,1); end=date(start.year+1,3,31)
    token=session.setdefault('library_csrf',secrets.token_urlsafe(32)); error=''; warning=''
    db.library_state.update_one({'_id':sid},{'$setOnInsert':{'rev':0,'settings':DEFAULT,'categories':[],'books':[],'loans':[],'purchases':[],'outbox':[],'events':[]}},upsert=True)
    try: sync(sid)
    except Exception: warning='Accounting sync pending; reopen Library to retry.'
    state=db.library_state.find_one({'_id':sid}); cfg=state['settings']; books=state['books']; loans=state['loans']; cats=state['categories']; purchases=state['purchases']; events=state['events']
    students=list(db.student_sessions.find({'school_id':sid,'academic_session':year,'status':'Active'},{'adm_code':1,'student_name':1,'class':1,'sec':1}))
    staff=list(teachers_collection.find({'school_id':{'$in':[sid,'SCH001'] if sid=='SCHOOL001' else [sid]},'status':'Active'},{'name':1,'type':1}))
    members={**{'S:'+str(x['adm_code']):x.get('student_name','')+' ('+str(x['adm_code'])+')' for x in students if 'adm_code' in x},**{'T:'+str(x['_id']):x.get('name','') for x in staff}}
    if request.method=='POST':
        try:
            nonce=val('nonce'); day=date.fromisoformat(val('date')); ds=day.isoformat()
            if not start<=day<=end: raise ValueError('Date must be in active session')
            if any(e['id']==nonce for e in events): return redirect(url_for('.view',page=page,saved=1))
            def book(code):
                b=next((x for x in books if x['code']==code),None)
                if not b: raise ValueError('Book not found')
                return b
            def loan():
                l=next((x for x in loans if x['id']==val('loan')),None)
                if not l: raise ValueError('Loan not found')
                return l
            def account(kind,amount,party,remarks):
                mode=val('mode'); ref=val('reference',mode!='Cash')
                if mode not in MODES or amount<=0: raise ValueError('Invalid payment')
                state['outbox'].append({'kind':kind,'doc':{'_id':'library:'+sid+':'+nonce,'school_id':sid,'academic_session':year,'nonce':nonce,'head_name':'Library Fine','date':ds,'amount_paise':amount,'payment_mode':mode,'reference':ref,'paid_to':party,'remarks':remarks,'is_cancelled':False,'library_link':True,'created_by':session['user'],'created_at_ist':datetime.now(IST).isoformat()}})
            if page=='settings':
                cfg.update({x:integer(x,1,365) for x in ('student_limit','staff_limit','student_days','staff_days')}); cfg['fine']=cents(val('fine'))
            elif page=='category':
                name=val('name');
                if name.casefold() in [x.casefold() for x in cats]: raise ValueError('Category exists')
                cats.append(name)
            elif page in ('book','purchase'):
                code=val('code'); title=val('title'); category=val('category')
                if category not in cats: raise ValueError('Select category')
                qty=integer('quantity',1,500) if page=='purchase' else 1
                codes=[code] if qty==1 else [f'{code}-{i:03d}' for i in range(1,qty+1)]
                if set(codes)&{b['code'] for b in books}: raise ValueError('Accession already exists')
                price=cents(val('price')) if page=='purchase' else 0
                for c in codes: books.append(dict(code=c,title=title,category=category,author=val('author',False),isbn=val('isbn',False),publisher=val('publisher',False),rack=val('rack',False),status='Available',price=price))
                if page=='purchase':
                    supplier=val('supplier'); invoice=val('invoice'); account('expense',price*qty,supplier,'Library purchase '+invoice); purchases.append(dict(date=ds,session=year,title=title,quantity=qty,supplier=supplier,invoice=invoice,amount=price*qty))
            elif page=='issue':
                b=book(val('code')); member=val('member'); typ='student' if member.startswith('S:') else 'staff'
                if member not in members or b['status']!='Available': raise ValueError('Invalid member or unavailable book')
                if sum(l['member']==member and l['status']=='Issued' for l in loans)>=cfg[typ+'_limit']: raise ValueError('Issue limit reached')
                b['status']='Issued'; loans.append(dict(id=nonce,code=b['code'],title=b['title'],member=member,name=members[member],session=year,issued=ds,due=(day+timedelta(days=cfg[typ+'_days'])).isoformat(),status='Issued',fine=0,paid=0,rate=cfg['fine']))
            elif page in ('return_book','renew','lost'):
                l=loan(); b=book(l['code'])
                if l['status']!='Issued' or day<date.fromisoformat(l['issued']): raise ValueError('Invalid open loan or date')
                overdue=max(0,(day-date.fromisoformat(l['due'])).days)*l['rate']
                if page=='renew':
                    if overdue: raise ValueError('Overdue loan must be returned before reissue')
                    typ='student' if l['member'].startswith('S:') else 'staff'; l['due']=(max(day,date.fromisoformat(l['due']))+timedelta(days=cfg[typ+'_days'])).isoformat()
                else:
                    status='Returned' if page=='return_book' else val('condition')
                    if status not in ('Returned','Lost','Damaged'): raise ValueError('Invalid condition')
                    l.update(status=status,closed=ds,closed_session=year,fine=overdue+(cents(val('recovery')) if page=='lost' else 0)); b['status']='Available' if status=='Returned' else status
            elif page=='fine':
                l=loan(); amount=cents(val('amount'))
                if l['status']=='Issued' or not 0<amount<=l['fine']-l['paid']: raise ValueError('Invalid fine payment')
                account('income',amount,l['name'],'Library fine '+l['code']); l['paid']+=amount
            else: raise ValueError('Read only page')
            events.append(dict(id=nonce,page=page,date=ds,session=year,user=session['user'],details={x:request.form.get(x,'') for x in ('code','member','loan','amount','condition')}))
            rev=state.pop('rev'); state.pop('_id'); result=db.library_state.update_one({'_id':sid,'rev':rev},{'$set':state,'$inc':{'rev':1}})
            if not result.modified_count: raise ValueError('Another update occurred. Reload and retry.')
            try: sync(sid)
            except Exception: pass
            return redirect(url_for('.view',page=page,saved=1))
        except (ValueError,ArithmeticError) as exc: error=str(exc)
        state=db.library_state.find_one({'_id':sid}); cfg=state['settings']; books=state['books']; loans=state['loans']; cats=state['categories']; purchases=state['purchases']; events=state['events']
    return render_template('library.html',page=page,pages=PAGES,year=year,cfg=cfg,books=books,loans=loans,cats=cats,purchases=purchases,events=events,members=members,csrf=token,nonce=secrets.token_urlsafe(24),error=error,warning=warning,saved=request.args.get('saved'),today=today.isoformat(),day=max(start,min(today,end)).isoformat(),start=start.isoformat(),end=end.isoformat(),modes=MODES,filter_member=request.args.get('member',''))

@library_bp.route('/receipt/<loan_id>')
def receipt(loan_id):
    from db import get_school
    sid=scope()['school_id']; state=db.library_state.find_one({'_id':sid}) or {}
    loan=next((l for l in state.get('loans',[]) if l['id']==loan_id),None)
    if not loan: abort(404)
    return render_template('library_receipt.html',l=loan,school=get_school(sid))
