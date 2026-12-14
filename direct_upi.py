from flask import Blueprint, request, session, abort, render_template_string, redirect, url_for
from fee_entry import db,col,scope,csrf,verify,ledger,cents,labels,next_receipt,IST
from datetime import datetime,timezone
import re
bp=Blueprint('direct_upi_bp',__name__)
@bp.route('/',methods=['GET','POST'])
def index():
    if session.get('role')!='admin' or not session.get('user'):abort(403)
    sc=scope(); sid=sc['school_id']; orders=db.direct_upi_requests
    message=''
    if request.method=='POST':
        verify()
        action=request.form.get('action')
        if action=='settings':
            vpa=request.form.get('upi_id','').strip(); name=request.form.get('upi_name','').strip()
            if not re.fullmatch(r'[A-Za-z0-9._-]+@[A-Za-z0-9.-]+',vpa) or not name:abort(400)
            result = db.school_master.update_one({'school_id':sid},{'$set':{'upi_id':vpa,'upi_name':name,'direct_upi_enabled':request.form.get('enabled')=='yes'}},upsert=True)
            return redirect(url_for('.index', saved='1'), code=303)
        else:
            o=orders.find_one({'_id':request.form.get('id'),'school_id':sid,'academic_session':sc['academic_session'],'status':{'$in':['pending','needs_review']}})
            if not o:abort(404)
            if action!='approve' or request.form.get('confirmed')!='yes':abort(400)
            token='direct-upi:'+o['_id']; s=col.find_one({**sc,'_id':o['student_id']})
            if not s:abort(409)
            existing=next((t for t in s.get('fee_payments',[]) if t.get('token')==token),None)
            if existing:orders.update_one({'_id':o['_id']},{'$set':{'status':'posted','receipt_no':existing['receipt_no']}})
            else:
                rows=ledger(s)
                if any(rows.get(m,{}).get(k,0)<v for m,h in o['allocation'].items() for k,v in h.items()):
                    orders.update_one({'_id':o['_id']},{'$set':{'status':'needs_review'}});abort(409,description='Ledger changed. Reconcile bank payment manually; do not collect again.')
                if col.find_one({'school_id':sid,'fee_payments.payment_details.payment_reference':o['utr']}):abort(409,description='Reference already recorded')
                heads={}
                for h in o['allocation'].values():
                    for k,v in h.items():heads[k]=heads.get(k,0)+v
                now=datetime.now(IST); receipt=next_receipt()
                t=dict(token=token,receipt_no=receipt,adm_code=s['adm_code'],student_name=s['student_name'],**{'class':s['class']},section=s['sec'],months=o['months'],due_breakdown=o['parts'],payment_details={'payment_reference':o['utr']},allocation=o['allocation'],heads=heads,labels=labels(s),paid=o['due'],late=o['late'],due=o['due'],date=now.replace(tzinfo=None),date_utc=now.astimezone(timezone.utc),date_ist=now.isoformat(),mode='UPI',remark='Direct UPI bank verified',collected_by=session['user'],is_cancelled=False)
                bal=sum(sum(h.values()) for h in rows.values())-o['due']
                result=col.update_one({**sc,'_id':s['_id'],'fee_payments.token':{'$ne':token},'fee_version':s.get('fee_version',{'$exists':False})},{'$push':{'fee_payments':t},'$inc':{'fee_version':1},'$set':{'balance_fee':bal/100,'paid_fee':(cents(s['total_fee'])+cents(s.get('previous_pending_fee'))-bal)/100}})
                if not result.modified_count:abort(409,description='Ledger changed. Reload and verify again.')
                orders.update_one({'_id':o['_id']},{'$set':{'status':'posted','receipt_no':receipt,'verified_by':session['user'],'verified_at':now}})
        return redirect(url_for('.index'))
    return render_template_string(TEMPLATE,csrf=csrf(),school=db.school_master.find_one({'school_id':sid}) or {},orders=list(orders.find({'school_id':sid,'academic_session':sc['academic_session'],'status':{'$in':['pending','needs_review','posted']}}).sort('created_at',-1).limit(200)))
TEMPLATE="""<!doctype html><meta charset=utf-8><style>body{font:15px Arial;padding:24px;background:#f4f7fb}section{background:white;padding:20px;margin:12px 0;border-radius:12px}input,button{padding:8px;margin:5px}button{background:#1765ae;color:white;border:0;border-radius:5px}</style><h2>Direct UPI verification</h2>{% if request.args.get('saved') == '1' %}<p style="color:green">UPI settings saved successfully.</p>{% endif %}<section><form method=post><input type=hidden name=csrf value="{{csrf}}"><input type=hidden name=action value=settings><label>School UPI ID <input name=upi_id required value="{{school.get('upi_id','')}}"></label><label>Account holder <input name=upi_name required value="{{school.get('upi_name','')}}"></label><label><input type=checkbox name=enabled value=yes {% if school.get('direct_upi_enabled') %}checked{% endif %}>Enable direct UPI</label><button type="submit">Save settings</button></form></section>{% for o in orders %}<section><b>{{o.adm_code}} | {{o.academic_session}} | {{o.status}}</b><p>{{o.months|join(', ')}} | INR {{'%.2f'|format(o.amount/100)}} | UTR {{o.utr}} | {{o.vpa}}</p>{% if o.status!='posted' %}<form method=post><input type=hidden name=csrf value="{{csrf}}"><input type=hidden name=id value="{{o._id}}"><input type=hidden name=action value=approve><label><input type=checkbox name=confirmed value=yes required>I verified the exact amount, UTR and receiving account in the bank statement.</label><button>Approve and post receipt</button></form>{% else %}Receipt {{o.receipt_no}}{% endif %}</section>{% else %}<p>No submitted payments.</p>{% endfor %}"""
