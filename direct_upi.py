from flask import Blueprint, request, session, abort, render_template_string, redirect, url_for
from fee_entry import db,col,scope,csrf,verify,ledger,cents,labels,next_receipt,IST
# DAKSH SCHOOL WING INTEGRATION
from school_wing_receipts import allocate as allocate_wing_receipt
from datetime import datetime,timezone
from direct_upi_routing import GROUPS, read_settings, validate_settings, valid_vpa
# DAKSH SCHOOL GROUP EXTENDED
from school_wing_receipts import config as group_config
bp=Blueprint('direct_upi_bp',__name__)
@bp.route('/',methods=['GET','POST'])
def index():
    if session.get('role')!='admin' or not session.get('user'):abort(403)
    sc=scope(); sid=sc['school_id']; orders=db.direct_upi_requests
    message=''
    school=db.school_master.find_one({'school_id':sid}) or {}
    group_mode=group_config(db,sid).get('upi_mode','legacy')
    settings=read_settings(school)
    enabled=school.get('direct_upi_enabled') is True
    legacy='direct_upi_accounts' not in school and enabled and bool(school.get('upi_id'))
    status=200
    if request.method=='POST':
        verify()
        action=request.form.get('action')
        if action=='settings':
            if group_mode!='legacy':abort(409,description='Manage group QR settings in School Group Master. Switch to legacy mode before editing legacy accounts.')
            enabled=request.form.get('enabled')=='yes'
            settings={g:{'upi_id':request.form.get(g+'_upi_id','').strip(),
                         'upi_name':request.form.get(g+'_upi_name','').strip()} for g in GROUPS}
            try:
                settings=validate_settings(request.form,enabled)
            except ValueError as exc:
                message=str(exc); status=400
            else:
                # One atomic document update. Removing old single-account keys
                # prevents a stale Parent server from using the wrong QR.
                result=db.school_master.update_one({'school_id':sid},{
                    '$set':{'direct_upi_accounts':settings,'direct_upi_enabled':enabled},
                    '$unset':{'upi_id':'','upi_name':''}
                })
                if not result.matched_count:abort(409,description='School master not found')
                return redirect(url_for('.index', saved='1'), code=303)
        else:
            o=orders.find_one({'_id':request.form.get('id'),'school_id':sid,'academic_session':sc['academic_session'],'status':{'$in':['pending','needs_review']}})
            if not o:abort(404)
            if action!='approve' or request.form.get('confirmed')!='yes':abort(400)
            # Use the receiving VPA saved in the request, never today's settings.
            if not valid_vpa(o.get('vpa')):abort(409,description='Receiving UPI ID missing. Reconcile the original payment manually.')

            s=col.find_one({**sc,'_id':o['student_id']})
            if not s:abort(409)
            from parent_payment_lock import payment_lock,PaymentBusy
            try:
                with payment_lock(db,s):
                    current=orders.find_one({'_id':o['_id'],'school_id':sid,'academic_session':sc['academic_session'],'status':{'$in':['pending','needs_review']}})
                    fresh=col.find_one({**sc,'_id':s['_id']})
                    if not current or not fresh:abort(409,description='Request changed; reload.')
                    approve_locked(sc,sid,orders,current,fresh)
            except PaymentBusy as e:abort(409,description=str(e))
            return redirect(url_for('.index'))
    return render_template_string(TEMPLATE,csrf=csrf(),settings=settings,enabled=enabled,legacy=legacy,group_mode=group_mode,groups=GROUPS,message=message,orders=list(orders.find({'school_id':sid,'academic_session':sc['academic_session'],'status':{'$in':['pending','needs_review','posted']}}).sort('created_at',-1).limit(200))),status
def approve_locked(sc,sid,orders,o,s):
    token='direct-upi:'+o['_id']
    if not valid_vpa(o.get('vpa')) or not o.get('utr'):abort(409,description='Original bank reference missing.')
    from payment_guard import overlaps,owner
    existing=next((t for t in s.get('fee_payments',[]) if t.get('token')==token),None)
    if existing and existing.get('is_cancelled'):abort(409,description='Original receipt cancelled; reconcile first.')
    if existing:orders.update_one({'_id':o['_id']},{'$set':{'status':'posted','receipt_no':existing['receipt_no']}})
    else:
        # Validate the original quote and do not trust any client-supplied amount.
        allocation=o.get('allocation')
        if not isinstance(allocation,dict) or not allocation or any(not isinstance(h,dict) or not h or any(type(v) is not int or v<=0 for v in h.values()) for h in allocation.values()) or any(type(o.get(k)) is not int or o[k]<0 for k in ('due','late','amount')) or o['due']<=0 or sum(v for h in allocation.values() for v in h.values())!=o['due'] or o['due']+o['late']!=o['amount']:
            abort(409,description='Original payment snapshot invalid; reconcile bank statement.')
        from datetime import timedelta
        recent=datetime.now(timezone.utc)-timedelta(days=1)
        for other in db.parent_payment_orders.find({**owner(s),'$or':[{'status':{'$in':['created','needs_review']}},{'status':'superseded','superseded_at':{'$gte':recent}}]}):
            if overlaps(other.get('allocation'),allocation):abort(409,description='Overlapping online payment needs reconciliation first.')
        rows=ledger(s)
        if any(rows.get(m,{}).get(k,0)<v for m,h in o['allocation'].items() for k,v in h.items()):
            orders.update_one({'_id':o['_id']},{'$set':{'status':'needs_review'}});abort(409,description='Ledger changed. Reconcile bank payment manually; do not collect again.')
        if col.find_one({'school_id':sid,'fee_payments.payment_details.payment_reference':o['utr']}):abort(409,description='Reference already recorded')
        heads={}
        for h in o['allocation'].values():
            for k,v in h.items():heads[k]=heads.get(k,0)+v
        try:wing=allocate_wing_receipt(db,s,next_receipt)
        except ValueError as exc:abort(409,description=str(exc))
        now=datetime.now(IST); receipt=wing["receipt_no"]
        t=dict(token=token,**wing,adm_code=s['adm_code'],student_name=s['student_name'],**{'class':s['class']},section=s['sec'],months=o['months'],due_breakdown=o['parts'],payment_details={'payment_reference':o['utr'],'receiving_upi_id':o['vpa'],'receiving_upi_name':o.get('upi_name',''),'upi_account_group':o.get('upi_account_group','legacy'),'upi_account_group_label':o.get('upi_account_group_label',''),'class_at_quote':o.get('class_at_quote','')},allocation=o['allocation'],heads=heads,labels=labels(s),paid=o['due'],late=o['late'],due=o['due'],date=now.replace(tzinfo=None),date_utc=now.astimezone(timezone.utc),date_ist=now.isoformat(),mode='UPI',remark='Direct UPI bank verified',collected_by=session['user'],is_cancelled=False)
        bal=sum(sum(h.values()) for h in rows.values())-o['due']
        if o.get('collection_type')=='head':
            t['collection_type']='head'
            t['student_balance_after']=bal
        result=col.update_one({**sc,'_id':s['_id'],'fee_payments.token':{'$ne':token},'fee_version':s.get('fee_version',{'$exists':False})},{'$push':{'fee_payments':t},'$inc':{'fee_version':1},'$set':{'balance_fee':bal/100,'paid_fee':(cents(s['total_fee'])+cents(s.get('previous_pending_fee'))-bal)/100}})
        if not result.modified_count:abort(409,description='Ledger changed. Reload and verify again.')
        orders.update_one({'_id':o['_id']},{'$set':{'status':'posted','receipt_no':receipt,'verified_by':session['user'],'verified_at':now}})
@bp.route('/reconciliation',methods=['GET','POST'])
def reconciliation():
    from security_admin import super_admin
    from payment_reconciliation import OPEN,resolve
    from parent_payment_lock import payment_lock,PaymentBusy
    if not super_admin():abort(403)
    sid=session.get('school_id') or 'SCHOOL001'
    collections={'online':db.parent_payment_orders,'upi':db.direct_upi_requests}
    error='';status=200
    if request.method=='POST':
        verify()
        kind=request.form.get('kind')
        if kind not in collections or request.form.get('confirmed')!='yes':abort(400)
        query={'_id':request.form.get('id'),'school_id':sid,'status':{'$in':list(OPEN[kind])}}
        order=collections[kind].find_one(query)
        if not order:abort(404)
        try:
            with payment_lock(db,{'school_id':sid,'academic_session':order['academic_session'],'_id':order['student_id']}):
                fresh=collections[kind].find_one(query)
                if not fresh:raise ValueError('Payment changed. Reload.')
                record=col.find_one({'school_id':sid,'academic_session':fresh['academic_session'],'_id':fresh['student_id']})
                if not record:raise ValueError('Student session unavailable. Preserve the bank record and contact support.')
                resolve(collections[kind],record,fresh,kind,request.form.get('decision'),request.form.get('evidence',''),request.form.get('reason',''),session['user'],request.form.get('receipt_no','').strip())
            return redirect(url_for('.reconciliation',saved='1'),code=303)
        except (ValueError,PaymentBusy) as exc:
            error=str(exc);status=409
    # Include old academic sessions: financial reconciliation outlives promotion.
    admission=request.args.get('adm','').strip()[:128]
    queries={'school_id':sid}
    if admission:queries['adm_code']=admission
    rows=[]
    for kind,c in collections.items():
        for order in c.find({**queries,'status':{'$in':list(OPEN[kind])}}).sort('created_at',-1).limit(150):
            rows.append((kind,order))
    return render_template_string(RECONCILIATION,rows=rows,csrf=csrf(),error=error,admission=admission),status

RECONCILIATION="""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Payment Reconciliation</title>
<style>body{font:15px Arial;background:#f4f7fb;color:#20344d;margin:20px}main{max-width:1100px;margin:auto}section{background:white;border:1px solid #dce5ef;padding:16px;border-radius:10px;margin:14px 0}input,select,textarea,button{padding:8px;margin:4px;max-width:100%;font:inherit}label{display:block}button{background:#174c85;color:white;border:0;border-radius:5px}.warn{color:#9a6000}.err{color:#a11}a{color:#174c85}</style>
<main><h2>Payment Reconciliation</h2><p><a href="{{url_for('.index')}}">Direct UPI Verification</a></p>
<p class="warn">Check the actual bank statement and payment gateway before recording a decision. This page does not refund money, mark unpaid fees as paid, or create a receipt. Never collect again when a debit is unresolved.</p>
{% if request.args.get('saved')=='1' %}<p style="color:green">Reconciliation decision recorded.</p>{% endif %}{% if error %}<p class="err">{{error}}</p>{% endif %}
<form method="get"><input name="adm" value="{{admission}}" placeholder="Admission code"><button>Search</button></form>
{% for kind,o in rows %}<section><b>{{kind|upper}} | {{o.adm_code}} | {{o.academic_session}} | {{o.status}}</b>
<p>Order / QR reference: {{o._id}} | Amount ₹{{'%.2f'|format(o.amount/100) if o.amount is number else 'Unknown'}} | {{o.months|default([])|join(', ')}}</p>
<p>Bank reference: {{o.payment_id or o.utr or 'Not yet submitted'}}</p>
{% if o.reconciliation_reason %}<p>Review reason: {{o.reconciliation_reason}}</p>{% endif %}
<form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="id" value="{{o._id}}"><input type="hidden" name="kind" value="{{kind}}">
<label>Decision<select name="decision" required><option value="">Select confirmed decision</option>{% if kind!='online' or not o.payment_id %}<option value="no_debit">Bank confirmed no debit / failed payment</option>{% endif %}<option value="refunded">Bank confirmed refund completed</option><option value="receipt_recorded">Same payment already recorded in an active receipt</option>{% if kind=='online' and o.status=='needs_review' %}<option value="retry_gateway">Request gateway verification again</option>{% endif %}</select></label>
<label>Existing receipt number (only for already recorded)<input name="receipt_no" maxlength="120"></label>
<label>Bank / gateway evidence reference<input name="evidence" minlength="3" maxlength="200" required></label>
<label>Reason<textarea name="reason" minlength="3" maxlength="500" required></textarea></label>
<label><input type="checkbox" name="confirmed" value="yes" required> I checked bank/gateway evidence and understand this does not create a refund or new receipt.</label><button>Record decision</button></form></section>
{% else %}<section>No unresolved payments found.</section>{% endfor %}</main>"""
TEMPLATE="""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Direct UPI Verification</title>
<style>
*{box-sizing:border-box}body{font:15px Arial,sans-serif;color:#18334d;padding:24px;background:#f4f7fb;margin:0}
main{max-width:1200px;margin:auto}section{background:white;padding:20px;margin:12px 0;border:1px solid #dce5ef;border-radius:12px}
h2{color:#174c85;margin:0 0 12px}h3{margin:0 0 12px;font-size:17px}.groups{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.group{padding:16px;border:1px solid #c4d8e9;border-radius:10px;background:#f7fbff}.junior h3{color:#087b72}.senior h3{color:#174c85}
.field{display:block;font-weight:bold;margin:9px 0}.field input{display:block;width:100%;padding:10px;margin:5px 0 0;border:1px solid #bbcbd9;border-radius:5px;background:white}
button{padding:10px 15px;background:#1765ae;color:white;border:0;border-radius:5px;font-weight:bold;cursor:pointer}.actions{display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin-top:16px}
.info{color:#174c85;background:#edf5ff;padding:12px;border-radius:6px}.warning{color:#845200;background:#fff4d7;padding:12px;border-radius:6px}.error{color:#992025;background:#fde8e7;padding:12px;border-radius:6px}
.success{color:#087b52;background:#e4f6ed;padding:12px;border-radius:6px}.muted{color:#53657a}.payee{background:#edf5ff;padding:12px;border-radius:6px;overflow-wrap:anywhere}
.order-heading{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.tag{font-size:12px;padding:4px 8px;border-radius:5px;background:#e6edf7}.tag.pending,.tag.needs_review{background:#fff4d7;color:#845200}.tag.posted{background:#e0f3e8;color:#14643d}
@media(max-width:650px){body{padding:12px}.groups{grid-template-columns:1fr}section{padding:14px}}
</style></head><body><main>
<h2>Direct UPI Verification</h2>
{% if request.args.get('saved') == '1' %}<p class="success">UPI settings saved successfully.</p>{% endif %}
{% if message %}<p class="error" role="alert">{{message}}</p>{% endif %}
<section>
{% if group_mode!='legacy' %}<p class="info">School group QR mode: {{group_mode}}. <a href="{{url_for('school_wing_bp.upi')}}">Manage group accounts</a>. Legacy settings below are preserved and cannot be changed until legacy mode is restored.</p>{% endif %}
{% if legacy %}<p class="warning">Legacy single-account routing is still active. The previous UPI ID is shown in the Nursery to 5th field for review. Confirm both accounts before saving.</p>{% endif %}
<form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="action" value="settings">
<div class="groups">
{% for key,label in groups.items() %}
<div class="group {{key}}"><h3>{{label}} Class</h3>
<label class="field">UPI ID <input type="text" name="{{key}}_upi_id" maxlength="254" autocomplete="off" value="{{settings[key].upi_id}}" placeholder="Enter receiving UPI ID"></label>
<label class="field">Account Holder Name <input type="text" name="{{key}}_upi_name" maxlength="120" value="{{settings[key].upi_name}}" placeholder="Enter account holder name"></label>
</div>
{% endfor %}
</div>
<p class="muted">Nursery, LKG, UKG and classes 1–5 use the first account. Classes 6–12, including streams, use the second. Both UPI IDs must be verified by the school and must be different. Parent and mobile QR codes are selected automatically from each student's saved class.</p>
<div class="actions"><label><input type="checkbox" name="enabled" value="yes" {% if enabled %}checked{% endif %}> Enable direct UPI</label><button type="submit" {% if group_mode!='legacy' %}disabled{% endif %}>Save legacy settings</button></div>
</form>
</section>
<h2>Submitted Payments</h2>
{% for o in orders %}<section>
<div class="order-heading"><b>{{o.adm_code}} | {{o.academic_session}}</b><span class="tag {{o.status}}">{{o.status}}</span></div>
<p>{{o.months|join(', ')}} | INR {{'%.2f'|format(o.amount/100)}} | UTR {{o.utr}}</p>
<div class="payee">
<b>Receiving Account at QR Generation</b><br>
Group: {{o.get('upi_account_group_label') or groups.get(o.get('upi_account_group'),o.get('upi_account_group') or 'Legacy / older QR')}}<br>
Class: {{o.get('class_at_quote') or 'Not recorded on older QR'}} {% if o.get('section_at_quote') %} / {{o.section_at_quote}}{% endif %}<br>
UPI ID: <strong>{{o.vpa or 'Missing — reconcile manually'}}</strong>
{% if o.get('upi_name') %}<br>Account Holder: {{o.upi_name}}{% endif %}
</div>
{% if o.status!='posted' %}<form method="post" class="actions"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="id" value="{{o._id}}"><input type="hidden" name="action" value="approve">
<label><input type="checkbox" name="confirmed" value="yes" required>I verified the exact amount, UTR and original receiving account in the bank statement.</label><button>Approve and post receipt</button>
</form>{% else %}<p>Receipt {{o.receipt_no}}</p>{% endif %}
</section>{% else %}<p>No submitted payments.</p>{% endfor %}
</main></body></html>"""
