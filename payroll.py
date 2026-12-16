from flask import Blueprint, request, session, abort, render_template, redirect, url_for
from db import school_db, teachers_collection, get_school
from fee_entry import scope, cents, IST
from datetime import datetime
import secrets

payroll_bp = Blueprint('payroll_bp', __name__)
FIELDS = ('basic','hra','allowance','deduction')

@payroll_bp.route('/master', methods=['GET','POST'])
def master():
    if not session.get('user') or session.get('role') != 'admin': abort(403)
    s = scope(); k = {x:s[x] for x in ('school_id','academic_session')}
    ids = [k['school_id'], 'SCH001'] if k['school_id']=='SCHOOL001' else [k['school_id']]
    people = list(teachers_collection.find({'school_id':{'$in':ids},'status':{'$ne':'Inactive'}},{'name':1,'type':1,'salary':1}).sort('name',1))
    roster = {str(p['_id']):p for p in people}
    col = school_db.salary_master
    token = session.setdefault('payroll_csrf',secrets.token_urlsafe(32))
    error = ''
    if request.method == 'POST':
        if not secrets.compare_digest(token,request.form.get('csrf','')): abort(403)
        try:
            sid = request.form.get('staff_id','')
            if sid not in roster: raise ValueError('Select active staff')
            v = {f:cents(request.form.get(f,'')) for f in FIELDS}
            if v['basic'] <= 0 or v['deduction'] > sum(v[f] for f in FIELDS[:3]): raise ValueError('Invalid salary or deduction')
            policy = request.form.get('policy','')
            if policy not in ('fixed','attendance'): raise ValueError('Invalid policy')
            remarks = request.form.get('remarks','').strip()
            if len(remarks) > 1000: raise ValueError('Remarks cannot exceed 1000 characters.')
            ident = ':'.join((k['school_id'],k['academic_session'],sid))
            col.update_one({'_id':ident,**k},{'$set':{**k,**v,'staff_id':sid,'staff_name':roster[sid].get('name',''),'policy':policy,'remarks':remarks,'updated_by':session['user'],'updated_at_ist':datetime.now(IST).isoformat(timespec='seconds')}},upsert=True)
            return redirect(url_for('.master',staff_id=sid,saved=1))
        except (ValueError,ArithmeticError) as exc: error=str(exc)
    configs = {r['staff_id']:r for r in col.find(k)}
    sid = request.values.get('staff_id','')
    if sid not in roster: sid = next(iter(roster),'')
    selected = configs.get(sid)
    if selected is None:
        try: basic = cents(str(roster.get(sid,{}).get('salary') or 0))
        except (ValueError,ArithmeticError): basic = 0
        selected = dict(basic=basic,hra=0,allowance=0,deduction=0,policy='fixed',remarks='')
    if request.method == 'POST' and error:
        selected = {**selected,'remarks':request.form.get('remarks','').strip()}
    return render_template('payroll_master.html',school=get_school(k['school_id']),year=k['academic_session'],roster=roster,configs=configs,sid=sid,selected=selected,fields=FIELDS,csrf=token,error=error,saved=request.args.get('saved'))

from datetime import date
from calendar import monthrange
from decimal import Decimal, ROUND_HALF_UP
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

PAGES={'generate':'Salary Generate','advance':'Advance Salary','payment':'Salary Payment','slip':'Salary Slip','monthly':'Monthly Report','pending':'Pending Salary','ledger':'Staff Ledger'}
MODES=('Cash','Online','Cheque','UPI')

@payroll_bp.route('/work/<kind>',methods=['GET','POST'])
def work(kind):
    if not session.get('user') or session.get('role')!='admin': abort(403)
    if kind not in PAGES: abort(404)
    s=scope(); k={x:s[x] for x in ('school_id','academic_session')}; prefix=':'.join(k.values())
    year=int(k['academic_session'][:4]); start=f'{year}-04-01'; end=f'{year+1}-03-31'
    today=max(start,min(end,datetime.now(IST).date().isoformat()))
    token=session.setdefault('payroll_csrf',secrets.token_urlsafe(32))
    month=request.values.get('month',today[:7]); sid=request.values.get('staff_id','')
    try:
        first=date.fromisoformat(month+'-01'); days=monthrange(first.year,first.month)[1]; last=first.replace(day=days).isoformat()
        if not start<=first.isoformat()<=end: raise ValueError()
    except ValueError: abort(400)
    ids=[k['school_id'],'SCH001'] if k['school_id']=='SCHOOL001' else [k['school_id']]
    roster={str(p['_id']):p for p in teachers_collection.find({'school_id':{'$in':ids}},{'name':1,'type':1,'status':1,'joining_date':1}).sort('name',1)}
    configs={r['staff_id']:r for r in school_db.salary_master.find(k)}
    salaries=school_db.payroll_monthly; expenses=school_db.expenses
    # Expense documents are the authoritative payment ledger; no second payment write.
    def paid(staff,mon):
        return list(expenses.find({**k,'payroll_staff':staff,'payroll_month':mon,'is_cancelled':{'$ne':True}}))
    error=''; ident=prefix+':'+month+':'+sid
    if request.method=='POST':
        if not secrets.compare_digest(token,request.form.get('csrf','')): abort(403)
        try:
            if sid not in roster: raise ValueError('Select staff')
            p=roster[sid]; now=datetime.now(IST).isoformat(timespec='seconds')
            if kind=='generate':
                if p.get('status')=='Inactive' or (p.get('joining_date') and str(p['joining_date'])[:10]>last): raise ValueError('Staff not eligible')
                c=configs.get(sid)
                if not c: raise ValueError('Save Salary Master first')
                gross=sum(c[f] for f in FIELDS[:3]); counts=dict.fromkeys(('P','A','L','HD','H'),0)
                for r in school_db.staff_attendance.find({'school_id':k['school_id'],'staff_id':sid,'date':{'$gte':first.isoformat(),'$lte':last}}):
                    if r.get('status') in counts: counts[r['status']]+=1
                loss=0
                if c['policy']=='attendance':
                    if not sum(counts.values()): raise ValueError('No attendance marked; review attendance first')
                    loss=int((Decimal(gross)*(Decimal(counts['A'])+Decimal(counts['HD'])/2)/days).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
                net=max(0,gross-c['deduction']-loss)
                salaries.update_one({'_id':ident},{'$setOnInsert':{**k,'staff_id':sid,'staff_name':p.get('name',''),'month':month,**{f:c[f] for f in FIELDS},'policy':c['policy'],'attendance':counts,'attendance_deduction':loss,'gross':gross,'net':net,'created_by':session['user'],'created_at_ist':now}},upsert=True)
            elif kind in ('advance','payment'):
                sal=salaries.find_one({'_id':ident,**k})
                if not sal: raise ValueError('Generate salary first')
                # One advance and one final settlement per employee/month; deterministic IDs prevent duplicate submissions.
                amount=cents(request.form.get('amount','')); mode=request.form.get('payment_mode',''); ref=request.form.get('reference','').strip(); day=date.fromisoformat(request.form.get('date','')).isoformat()
                if not start<=day<=end or mode not in MODES or (mode!='Cash' and not ref) or len(ref)>100: raise ValueError('Invalid payment details')
                prior=paid(sid,month); balance=sal['net']-sum(r['amount_paise'] for r in prior)
                if kind=='advance' and (any(r['payroll_kind']=='payment' for r in prior) or not 0<amount<balance): raise ValueError('Advance must be less than pending salary; no advance after settlement')
                if kind=='payment' and (amount!=balance or amount<=0): raise ValueError('Enter exact remaining salary')
                # Serialize advance/final payment using an atomic lock on the salary record.
                lock=secrets.token_hex(16)
                if not salaries.update_one({'_id':ident,'payment_lock':{'$exists':False}},{'$set':{'payment_lock':lock}}).matched_count: raise ValueError('Payment busy; retry or contact administrator')
                try:
                    prior=paid(sid,month); balance=sal['net']-sum(r['amount_paise'] for r in prior)
                    if kind=='advance' and (any(r['payroll_kind']=='payment' for r in prior) or not 0<amount<balance): raise ValueError('Invalid advance')
                    if kind=='payment' and (amount!=balance or amount<=0): raise ValueError('Balance changed; reload')
                    head=school_db.expense_heads.find_one_and_update({**k,'name_key':'staff salary'},{'$setOnInsert':{**k,'name':'Staff Salary','name_key':'staff salary','created_by':session['user'],'created_at_ist':now}},upsert=True,return_document=ReturnDocument.AFTER)
                    seq=school_db.counters.find_one_and_update({'_id':'expense:'+prefix},{'$inc':{'seq':1}},upsert=True,return_document=ReturnDocument.AFTER)['seq']
                    expenses.insert_one({**k,'_id':'payroll:'+ident+':'+kind,'voucher_no':f'EXP-{seq:05d}','head_id':head['_id'],'head_name':head['name'],'date':day,'amount_paise':amount,'payment_mode':mode,'reference':ref,'paid_to':sal['staff_name'],'remarks':kind+' '+month,'is_cancelled':False,'payroll_staff':sid,'payroll_month':month,'payroll_kind':kind,'created_by':session['user'],'created_at_ist':now})
                finally: salaries.update_one({'_id':ident,'payment_lock':lock},{'$unset':{'payment_lock':''}})
            else: abort(405)
            return redirect(url_for('.work',kind=kind,month=month,staff_id=sid,saved=1))
        except (ValueError,ArithmeticError,DuplicateKeyError) as exc: error=str(exc)
    q=dict(k)
    if kind!='ledger': q['month']=month
    if sid: q['staff_id']=sid
    rows=[]
    for r in salaries.find(q).sort([('month',1),('staff_name',1)]):
        r['payments']=paid(r['staff_id'],r['month']); r['paid']=sum(x['amount_paise'] for x in r['payments']); r['balance']=r['net']-r['paid']
        if kind!='pending' or r['balance']>0: rows.append(r)
    return render_template('payroll_work.html',kind=kind,title=PAGES[kind],school=get_school(k['school_id']),year=k['academic_session'],month=month,start=start,end=end,today=today,roster=roster,sid=sid,rows=rows,csrf=token,error=error,saved=request.args.get('saved'),modes=MODES)
