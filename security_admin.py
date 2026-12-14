from datetime import datetime, timezone, timedelta
import secrets
from flask import Blueprint, request, session, abort, render_template, redirect, url_for, g
from db import school_db, users_collection

bp = Blueprint('security_admin', __name__)
MODULES = {'master_bp':'Admission','fee_entry_bp':'Fee Entry','receipt_bp':'Receipts','studledg_bp':'Ledger','dailyreport_bp':'Daily Report','defaulter_bp':'Defaulters','fee_reminder_bp':'Fee Reminder'}
IST = timezone(timedelta(hours=5, minutes=30))
def school(): return session.get('school_id') or 'SCHOOL001'
def policy():
    return school_db.user_permissions.find_one({'school_id':school(),'username':session.get('user')})
def permitted(module, write=False):
    if session.get('role') != 'clerk': return True
    p = policy()
    return p is None or module in p.get('write' if write else 'view', [])
def install(app):
    @app.context_processor
    def context(): return {'module_allowed':permitted}
    @app.before_request
    def security_guard():
        g.audit_actor = session.get('user')
        g.audit_school = school()
        g.audit_role = session.get('role')
        if g.audit_role == 'clerk' and request.blueprint in MODULES:
            # A read-only grant blocks every request to a route supporting writes,
            # including GET, because legacy handlers may mutate via GET.
            rule = request.url_rule
            write = bool(rule and set(rule.methods or ()) & {'POST','PUT','PATCH','DELETE'}) or request.method not in ('GET','HEAD','OPTIONS')
            if not permitted(request.blueprint) or (write and not permitted(request.blueprint, True)):
                abort(403)
    @app.after_request
    def audit(response):
        actor = getattr(g,'audit_actor',None) or session.get('user')
        endpoint = request.endpoint or ''
        if actor and endpoint != 'static' and (request.method not in ('GET','HEAD','OPTIONS') or endpoint in ('logout','login') or response.status_code == 403):
            try:
                school_db.audit_events.insert_one({'school_id':getattr(g,'audit_school',school()) if getattr(g,'audit_actor',None) else school(),'username':actor,'role':getattr(g,'audit_role',None) or session.get('role'),'endpoint':endpoint,'method':request.method,'status':response.status_code,'time_ist':datetime.now(IST).isoformat(timespec='seconds')})
            except Exception:
                app.logger.exception('Audit event write failed')
        return response

@bp.before_request
def admin_only():
    if not session.get('user') or session.get('role') != 'admin': abort(403)
    if request.method == 'POST' and (not session.get('security_csrf') or not secrets.compare_digest(session['security_csrf'],request.form.get('csrf',''))): abort(400)

@bp.route('/permissions',methods=['GET','POST'])
def permissions():
    roster = list(users_collection.find({'school_id':school(),'role':'clerk'},{'username':1}))
    names = sorted({u['username'] for u in roster if u.get('username')})
    selected = request.values.get('username','')
    if selected and selected not in names: abort(404)
    if request.method == 'POST':
        if not selected: abort(400)
        view = sorted(set(request.form.getlist('view')) & MODULES.keys())
        write = sorted(set(request.form.getlist('write')) & set(view))
        school_db.user_permissions.update_one({'school_id':school(),'username':selected},{'$set':{'view':view,'write':write,'updated_by':session['user'],'updated_at':datetime.now(IST).isoformat()}},upsert=True)
        return redirect(url_for('.permissions',username=selected))
    p = school_db.user_permissions.find_one({'school_id':school(),'username':selected}) if selected else None
    session.setdefault('security_csrf',secrets.token_urlsafe(32))
    return render_template('security_permissions.html',names=names,selected=selected,modules=MODULES,policy=p,csrf=session['security_csrf'])

@bp.get('/audit')
def events():
    q={'school_id':school()}
    for field in ('username','endpoint'):
        value=request.args.get(field,'').strip()
        if value: q[field]=value
    rows=list(school_db.audit_events.find(q).sort('_id',-1).limit(500))
    return render_template('security_audit.html',rows=rows)
