from flask import Blueprint, request, session, abort, render_template, redirect, url_for
from fee_entry import scope, cents, IST, records
from db import school_db, get_school
from datetime import datetime, date
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from bson import ObjectId
import secrets

expense_bp = Blueprint('expense_bp', __name__)
MODES = ('Cash','Online','Cheque','UPI')

@expense_bp.before_request
def guard():
    if not session.get('user') or session.get('role') != 'admin': abort(403)
    if request.method == 'POST' and not secrets.compare_digest(session.get('expense_csrf','!'), request.form.get('csrf','')): abort(403)

def key():
    s=scope(); return {k:s[k] for k in ('school_id','academic_session')}

def text(name, limit=200, required=True):
    v=request.form.get(name,'').strip()
    if len(v)>limit or (required and not v): raise ValueError('Invalid '+name)
    return v

@expense_bp.route('/<mode>', methods=['GET','POST'])
def index(mode):
    if mode not in ('heads','entry'): abort(404)
    k=key(); heads=school_db.expense_heads; expenses=school_db.expenses
    token=session.setdefault('expense_csrf',secrets.token_urlsafe(32)); error=''
    today=datetime.now(IST).date().isoformat()
    if request.method=='POST':
        try:
            now=datetime.now(IST)
            audit={'created_by':session['user'],'created_at_ist':now.isoformat(timespec='seconds')}
            if mode=='heads':
                name=text('name',100)
                heads.update_one({**k,'name_key':name.casefold()},{'$setOnInsert':{**k,'name':name,'name_key':name.casefold(),**audit}},upsert=True)
            else:
                hid=text('head_id',24)
                if not ObjectId.is_valid(hid): raise ValueError('Invalid expense head')
                h=heads.find_one({**k,'_id':ObjectId(hid)})
                if not h: raise ValueError('Select expense head')
                day=date.fromisoformat(text('date',10)); year=int(k['academic_session'][:4])
                if not date(year,4,1)<=day<=date(year+1,3,31): raise ValueError('Date must be within active academic session')
                amount=cents(text('amount',30)); payment=text('payment_mode',20)
                if amount<=0 or payment not in MODES: raise ValueError('Invalid amount or payment mode')
                ref=text('reference',100,payment!='Cash'); paid_to=text('paid_to'); remarks=text('remarks',500,False)
                nonce=text('nonce',80)
                if expenses.find_one({**k,'nonce':nonce}): return redirect(url_for('.index',mode=mode,saved=1))
                seq=school_db.counters.find_one_and_update({'_id':'expense:'+k['school_id']+':'+k['academic_session']},{'$inc':{'seq':1}},upsert=True,return_document=ReturnDocument.AFTER)['seq']
                expenses.insert_one({**k,**audit,'_id':k['school_id']+':'+k['academic_session']+':'+nonce,'nonce':nonce,'voucher_no':f'EXP-{seq:05d}','head_id':h['_id'],'head_name':h['name'],'date':day.isoformat(),'amount_paise':amount,'payment_mode':payment,'reference':ref,'paid_to':paid_to,'remarks':remarks,'is_cancelled':False})
            return redirect(url_for('.index',mode=mode,saved=1))
        except DuplicateKeyError:
            error='Duplicate entry. Please check saved records.'
        except (ValueError, ArithmeticError) as exc: error=str(exc)
    year=int(k['academic_session'][:4]); start=f'{year}-04-01'; end=f'{year+1}-03-31'
    return render_template('expense.html',mode=mode,school=get_school(k['school_id']),year=k['academic_session'],heads=list(heads.find(k).sort('name',1)),rows=list(expenses.find(k).sort([('date',-1),('voucher_no',-1)]).limit(50)) if mode=='entry' else [],csrf=token,nonce=secrets.token_urlsafe(24),error=error,saved=request.args.get('saved'),today=max(start,min(today,end)),start=start,end=end,modes=MODES)


REPORTS = {'daily':'Daily Expense Report','monthly':'Monthly Expense Report','headwise':'Head Wise Expense Report','statement':'Income & Expense Statement','cashbook':'Cash Book','modify':'Modify Expense','cancel':'Cancel Expense','income':'Other Income Entry'}

@expense_bp.route('/report/<kind>', methods=['GET','POST'])
def report(kind):
    if kind not in REPORTS: abort(404)
    k=key(); year=int(k['academic_session'][:4]); start=f'{year}-04-01'; end=f'{year+1}-03-31'
    today=max(start,min(datetime.now(IST).date().isoformat(),end))
    token=session.setdefault('expense_csrf',secrets.token_urlsafe(32))
    expenses=school_db.expenses; income=school_db.other_income; heads=list(school_db.expense_heads.find(k).sort('name',1))
    error=''; selected=None
    def valid_day(v):
        d=date.fromisoformat(v).isoformat()
        if not start<=d<=end: raise ValueError('Date outside academic session')
        return d
    def fields():
        day=valid_day(text('date',10)); amount=cents(text('amount',30)); payment=text('payment_mode',20)
        if amount<=0 or payment not in MODES: raise ValueError('Invalid amount or payment mode')
        return dict(date=day,amount_paise=amount,payment_mode=payment,reference=text('reference',100,payment!='Cash'),remarks=text('remarks',500,False))
    if request.method=='POST':
        try:
            now=datetime.now(IST).isoformat(timespec='seconds')
            if kind=='income':
                v=fields(); nonce=text('nonce',80); ident=k['school_id']+':'+k['academic_session']+':'+nonce
                if not income.find_one({'_id':ident}):
                    seq=school_db.counters.find_one_and_update({'_id':'income:'+k['school_id']+':'+k['academic_session']},{'$inc':{'seq':1}},upsert=True,return_document=ReturnDocument.AFTER)['seq']
                    income.insert_one({**k,**v,'_id':ident,'voucher_no':f'INC-{seq:05d}','head_name':text('head_name',100),'paid_to':text('paid_to'),'created_by':session['user'],'created_at_ist':now,'is_cancelled':False})
            elif kind in ('modify','cancel'):
                ident=text('id',250); q={**k,'_id':ident,'is_cancelled':{'$ne':True}}
                old=expenses.find_one(q)
                if not old: raise ValueError('Active voucher not found')
                if old.get('library_link'): raise ValueError('Library vouchers cannot be modified or cancelled here')
                if old.get('payroll_staff'): raise ValueError('Payroll vouchers cannot be modified or cancelled here')
                q['revision']=old.get('revision',{'$exists':False})
                if kind=='cancel':
                    v=dict(is_cancelled=True,cancel_reason=text('reason',500),cancelled_by=session['user'],cancelled_at_ist=now)
                else:
                    v=fields(); hid=text('head_id',24)
                    if not ObjectId.is_valid(hid): raise ValueError('Invalid head')
                    head=school_db.expense_heads.find_one({**k,'_id':ObjectId(hid)})
                    if not head: raise ValueError('Invalid head')
                    v.update(head_id=head['_id'],head_name=head['name'],paid_to=text('paid_to'),modified_by=session['user'],modified_at_ist=now)
                audit={ 'action':kind,'by':session['user'],'at':now,'previous':{a:old.get(a) for a in ('date','amount_paise','payment_mode','reference','remarks','head_id','head_name','paid_to','is_cancelled')}}
                if not expenses.update_one(q,{'$set':v,'$inc':{'revision':1},'$push':{'history':audit}}).matched_count: raise ValueError('Voucher changed; retry')
            else: abort(405)
            return redirect(url_for('.report',kind=kind,saved=1))
        except (ValueError,ArithmeticError,DuplicateKeyError) as exc: error=str(exc)
    try:
        a=valid_day(request.args.get('from',today if kind=='daily' else start)); z=valid_day(request.args.get('to',today if kind=='daily' else end))
        if kind=='daily': z=a
        if kind=='monthly':
            import calendar
            d=date.fromisoformat(request.args.get('month',today[:7])+'-01'); a=valid_day(d.isoformat()); z=valid_day(d.replace(day=calendar.monthrange(d.year,d.month)[1]).isoformat())
        if a>z: raise ValueError('Invalid date range')
        mode=request.args.get('payment','All'); head=request.args.get('head','')
        if mode not in ('All',*MODES): raise ValueError('Invalid payment mode')
    except ValueError as exc: abort(400,description=str(exc))
    q={**k,'date':{'$gte':a,'$lte':z}}
    if mode!='All': q['payment_mode']=mode
    eq=dict(q)
    if head and kind=='headwise': eq['head_name']=head
    rows=list(expenses.find(eq).sort([('date',1),('voucher_no',1)]))
    if kind in ('modify','cancel') and request.args.get('id'): selected=expenses.find_one({**k,'_id':request.args['id'],'is_cancelled':{'$ne':True}})
    ins=list(income.find(q).sort('date',1)) if kind in ('income','statement','cashbook') else []
    active=[r for r in rows if not r.get('is_cancelled')]; ins=[r for r in ins if not r.get('is_cancelled')]
    fees=[]
    if kind in ('statement','cashbook'):
        for t in records():
            day=t['date'].date().isoformat()
            if a<=day<=z and not t.get('is_cancelled') and (mode=='All' or t['mode']==mode):
                fees.append(dict(date=day,voucher_no=t['receipt_no'],head_name='Fee collection',payment_mode=t['mode'],amount_paise=t['paid']+t['late']))
    if kind=='cashbook':
        active=[r for r in active if r['payment_mode']=='Cash']; ins=[r for r in ins if r['payment_mode']=='Cash']; fees=[r for r in fees if r['payment_mode']=='Cash']
    groups={}
    for r in active: groups[r['head_name']]=groups.get(r['head_name'],0)+r['amount_paise']
    ledger=sorted([(r,1) for r in fees+ins]+[(r,-1) for r in active],key=lambda x:(x[0]['date'],x[0]['voucher_no']))
    return render_template('expense_report.html',kind=kind,title=REPORTS[kind],school=get_school(k['school_id']) or {},year=k['academic_session'],start=start,end=end,a=a,z=z,today=today,mode=mode,modes=MODES,head=head,heads=heads,rows=rows,ins=ins,selected=selected,csrf=token,nonce=secrets.token_urlsafe(24),error=error,saved=request.args.get('saved'),groups=groups,ledger=ledger,expense_total=sum(r['amount_paise'] for r in active),income_total=sum(r['amount_paise'] for r in ins),fee_total=sum(r['amount_paise'] for r in fees))
