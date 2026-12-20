from datetime import datetime, timezone, timedelta
import secrets
import hashlib
import re
from werkzeug.security import check_password_hash, generate_password_hash
from pymongo.errors import DuplicateKeyError
from flask import Blueprint, request, session, abort, render_template, redirect, url_for, g, flash, jsonify, render_template_string, current_app
from pymongo.errors import PyMongoError
from db import school_db, users_collection
bp = Blueprint('security_admin', __name__)
IST = timezone(timedelta(hours=5, minutes=30))
CLERK = {'master_bp':('Admission','view add print'),'fee_entry_bp':('Fee Entry','view add'),'receipt_bp':('Receipts','view print'),'studledg_bp':('Ledger','view print'),'dailyreport_bp':('Daily Report','view print'),'defaulter_bp':('Defaulters','view print'),'fee_reminder_bp':('Fee Reminder','view add')}
TEACHER = {'attendance':('Attendance Entry','view add edit'),'attendance_report':('Attendance Report','view print'),'students':('Student List (mobile)','view'),'marks':('Marks Entry','view add edit'),'report':('Report Card','view print'),'homework':('Homework','view add edit delete'),'notice':('Notice Board','view'),'circular':('Circular','view'),'chat':('Chat Box','view add')}
ADMIN={'home': ('Dashboard', 'view'), 'master_bp': ('Admission', 'view'), 'fee_entry_bp': ('Fee Entry', 'view'), 'receipt_bp': ('Receipts', 'view'), 'studledg_bp': ('Student Ledger', 'view'), 'dailyreport_bp': ('Daily Report', 'view'), 'defaulter_bp': ('Defaulters', 'view'), 'fee_reminder_bp': ('Fee Reminder', 'view'), 'expense_bp': ('Expenses', 'view'), 'payroll_bp': ('Payroll', 'view'), 'library_bp': ('Library', 'view'), 'exam_config': ('Exam Configuration', 'view'), 'report_card_bp': ('Report Cards', 'view'), 'marks_entry_bp': ('Marks Entry', 'view'), 'attendance_bp': ('Attendance', 'view'), 'transport_bp': ('Transport', 'view'), 'transport_settings': ('Transport Settings', 'view'), 'school_settings': ('School Settings', 'view'), 'academic_sessions': ('Academic Sessions', 'view'), 'fee_heads': ('Fee Heads', 'view'), 'dynamic_structure': ('Fee Structure', 'view'), 'student_promotion': ('Promotion', 'view'), 'student_crud_bp': ('Student Modify', 'view'), 'classrpt_bp': ('Class Report', 'view'), 'tc_issue_bp': ('Transfer Certificate', 'view'), 'teachers_staff_bp': ('Teachers and Staff', 'view'), 'school_communication': ('Communication', 'view'), 'homework_bp': ('Homework', 'view'), 'timetable_bp': ('Timetable', 'view'), 'direct_upi_bp': ('UPI Verification', 'view'), 'transaction_cancel': ('Transaction Cancel', 'view'), 'feestru_bp': ('Fee Structure Legacy', 'view')}
ADMIN.pop('teachers_staff_bp',None)
ADMIN.update({k:CLERK[k] for k in ('master_bp','fee_entry_bp','receipt_bp','studledg_bp','dailyreport_bp')})
# Accounts menu: the two Student screens intentionally have separate grants,
# although both use student_crud_bp. Retain existing seven grant keys.
CLERK = {
    'master_bp': ('New Admission', 'view add print'),
    'student_details': ('Student Details', 'view'),
    'fee_entry_bp': ('Fee Entry', 'view add'),
    'receipt_bp': ('Re-Print Receipts', 'view print'),
    'studledg_bp': ('Student Ledger', 'view print'),
    'dailyreport_bp': ('Daily Report', 'view print'),
    'defaulter_bp': ('Defaulter Report', 'view print'),
    'fee_reminder_bp': ('Fee Reminder', 'view add'),
    'student_crud_bp': ('Student Modify', 'view edit print'),
    'classrpt_bp': ('Class Report', 'view print'),
}
NEW_CLERK_MODULES = {'student_details','student_crud_bp','classrpt_bp'}
ROLES={'admin':ADMIN,'clerk':CLERK,'teacher':TEACHER}
def account_active(user):
    return bool(user) and user.get('active', True) is not False and str(user.get('status', '')).lower() not in ('inactive','disabled')

def account_version(user):
    # Preserve old admin/mobile sessions until an account change rotates its revision.
    material = user.get('password_hash', '')
    revision = user.get('auth_revision', '')
    if revision:
        material += ':' + str(revision)
    return hashlib.sha256(material.encode()).hexdigest()

def record_login(user):
    # Do not make a valid login fail just because a last-login timestamp cannot be written.
    try:
        users_collection.update_one({'_id':user['_id']}, {'$set':{'last_login_ist':datetime.now(IST).isoformat(timespec='seconds')}})
    except PyMongoError:
        current_app.logger.exception('Last login timestamp could not be saved')

def super_identity():
    # One permanent owner for this database; never fall back after initialization.
    owners = school_db.security_identity
    owner = owners.find_one({'_id':'super_admin'})
    if owner is None:
        matches = list(users_collection.find({'role':'admin','username':{'$regex':'^admin$','$options':'i'}}).limit(2))
        if len(matches) != 1: return None
        try:
            owners.insert_one({'_id':'super_admin','user_id':matches[0]['_id']})
        except DuplicateKeyError: pass
        owner = owners.find_one({'_id':'super_admin'})
    return owner.get('user_id') if owner else None

def is_super(role, username):
    if role != 'admin' or not username: return False
    uid = super_identity()
    return uid is not None and users_collection.find_one({'_id':uid,'role':'admin','username':username,'active':{'$ne':False},'status':{'$nin':['inactive','disabled']}}) is not None
def super_admin():
    return session.get('role')=='admin' and bool(session.get('account_id')) and str(super_identity())==session['account_id'] and is_super('admin',session.get('user'))
def admin_module(ep):
    if ep in ('home',): return ep
    if ep.startswith('fee_entry_bp.') and 'cancel' in ep: return 'transaction_cancel'
    return ep.split('.')[0]
def admin_menu_allowed(ep):
    return super_admin() or permitted(admin_module(ep))
def school(): return session.get('school_id') or 'SCHOOL001'
def allowed(role, sid, username, module, action='view'):
    if is_super(role,username): return True
    if not username or module not in ROLES.get(role,{}): return False
    if action not in ROLES[role][module][1].split(): return False
    key=(role,sid,username)
    cache=g.setdefault('permission_cache',{})
    if key not in cache:
        cache[key]=school_db.user_permissions.find_one({'school_id':sid,'username':username,'role':role})
        if cache[key] is None and role=='clerk': cache[key]=school_db.user_permissions.find_one({'school_id':sid,'username':username,'role':{'$exists':False}})
    p=cache[key]
    if p is None:
        # Unconfigured Admin and Clerk accounts have no module access.
        # Preserve the existing Teacher default.
        return role=='teacher'
    if 'grants' in p: return 'view' in p['grants'].get(module,[]) and action in p['grants'].get(module,[])
    return module in p.get('view',[]) and (action in ('view','print') or module in p.get('write',[]))
def permitted(module, action='view'):
    if isinstance(action,bool): action='add' if action else 'view'
    return allowed(session.get('role'),school(),session.get('user'),module,action)
def require(module,action='view'):
    if not permitted(module,action): abort(403)
def require_clerk_student_route(name, method):
    # Explicit allowlist: a future route must not inherit access automatically.
    if name in ('complete_details','complete_details_photo') and method in ('GET','HEAD'):
        require('student_details')
    elif name in ('home','modify_admission','search_students') and method in ('GET','HEAD'):
        require('student_crud_bp')
    elif name=='update_admission' and method=='POST':
        require('student_crud_bp','edit')
    elif name=='print_admission' and method in ('GET','HEAD'):
        require('student_crud_bp','print')
    elif name=='download_document' and method in ('GET','HEAD'):
        # Both screens link to the same read-only document endpoint.
        if not (permitted('student_details') or permitted('student_crud_bp')):
            abort(403)
    else:
        abort(403)

def install(app):
    @app.errorhandler(403)
    def permission_denied(error):
        message = 'You do not have permission to perform this action. Please contact the administrator.'
        if request.is_json or request.path.startswith('/api/'):
            return jsonify(success=False, message=message), 403
        return render_template_string('<main style="font:16px Arial;padding:30px;color:#9b2525"><h2>Access denied</h2><p>{{message}}</p><button onclick="history.back()">Go Back</button></main>', message=message), 403
    @app.context_processor
    def context():
        from security_runtime import csrf_token
        return {'module_allowed':permitted,'super_admin':super_admin,'admin_menu_allowed':admin_menu_allowed,'sgn_csrf':csrf_token}
    @app.before_request
    def security_guard():
        g.audit_actor=session.get('user'); g.audit_school=school(); g.audit_role=session.get('role')
        role=g.audit_role; ep=request.endpoint or ''; b=request.blueprint; name=ep.rsplit('.',1)[-1]; post=request.method=='POST'
        if role in ROLES:
            u=users_collection.find_one({'username':session.get('user'),'role':role})
            # Every staff request is bound to the same account identity and credential revision.
            if not account_active(u) or str(u['_id'])!=session.get('account_id') or account_version(u)!=session.get('account_version') or (u.get('school_id') or 'SCHOOL001')!=school():
                session.clear()
                return redirect(url_for('login'))
        if role not in ROLES or super_admin(): return
        if b=='studledg_mob_bp': return
        if ep in ('static','login','logout','dashboard','teacher_login_bp.teacher_login','teacher_login_bp.teacher_dashboard','teacher_login_bp.teacher_logout') or b=='mobile_staff': return
        if not ep: return  # Let Flask return its normal 404.
        if ep=='fee_entry_bp.live_student_search' and request.method in ('GET','HEAD') and role in ('admin','clerk'):
            if permitted('fee_entry_bp') or permitted('studledg_bp'): return
            abort(403)
        if role=='admin':
            m=admin_module(ep)
            if m not in ADMIN: abort(403)
            action='view'
            if m in ('master_bp','fee_entry_bp') and name in ('save_master','save_planned','receive_payment'): action='add'
            if name=='admission_detail' or (m=='dailyreport_bp' and request.form.get('export')): action='print'
            if name=='reprint_receipt': require('receipt_bp','print'); return
            require(m,action)
            return
        if role=='clerk':
            if b=='student_crud_bp':
                require_clerk_student_route(name, request.method)
                return
            if b=='classrpt_bp':
                # POST filters a report; it does not mutate records.
                if name!='class_report' or request.method not in ('GET','HEAD','POST'): abort(403)
                require('classrpt_bp')
                return
            if ep=='master_bp.student_photo' and request.method in ('GET','HEAD'):
                # Modify form may use the admission photo route. The route itself
                # still checks school, academic session and student status.
                if permitted('master_bp') or permitted('student_crud_bp') or permitted('student_details'):
                    return
                abort(403)
            if b not in CLERK or name=='transaction_cancel_home': abort(403)
            if name=='reprint_receipt': require('receipt_bp','print'); return
            action='view'
            if name in ('save_master','save_planned','receive_payment','open_chat','send'): action='add'
            if name=='admission_detail' or (b=='dailyreport_bp' and request.form.get('export')): action='print'
            require(b,action)
        else:
            if b=='attendance_bp':
                if name not in ('teacher_attendance','teacher_attendance_students','teacher_attendance_report','attendance_entry','get_students','save_attendance','load_attendance','monthly_attendance_data','student_photo'): abort(403)
                if name=='student_photo':
                    if not (permitted('attendance') or permitted('attendance_report')): abort(403)
                else: require('attendance_report' if name in ('teacher_attendance_report','monthly_attendance_data') else 'attendance')
            elif b=='marks_entry_bp': require('marks')
            elif b=='homework_bp' and name.startswith('teacher_homework'):
                require('homework', 'delete' if name.endswith('_delete') else 'edit' if name.endswith('_edit') else 'add' if name.endswith('_add') else 'view')
            elif b=='report_card_bp' and name!='examination_analysis': require('report','print' if name=='print_all_report_cards' else 'view')
            elif ep=='school_communication.teacher_communication': require(request.view_args['kind'],'add' if post else 'view')
            else: abort(403)
    @app.after_request
    def audit(response):
        actor = getattr(g,'audit_actor',None) or session.get('user')
        endpoint = request.endpoint or ''
        if actor and endpoint != 'static' and (request.method not in ('GET','HEAD','OPTIONS') or endpoint in ('logout','login') or response.status_code == 403):
            try:
                school_db.audit_events.insert_one({'school_id':getattr(g,'audit_school',school()) if getattr(g,'audit_actor',None) else school(),'username':actor,'role':getattr(g,'audit_role',None) or session.get('role'),'endpoint':endpoint,'method':request.method,'status':response.status_code,'time_ist':datetime.now(IST).isoformat(timespec='seconds')})
            except Exception:
                app.logger.exception('Audit event write failed')
        if session.get('role') in ROLES or request.blueprint == 'security_admin':
            response.headers['Cache-Control'] = 'no-store, private'
        return response

@bp.before_request
def admin_only():
    if not super_admin(): abort(403)
    if request.method=='POST':
        expected=session.get('security_csrf','')
        supplied=request.form.get('csrf','')
        if not expected or not supplied or not supplied.isascii() or not secrets.compare_digest(expected,supplied): abort(400)
@bp.route('/permissions',methods=['GET','POST'])
def permissions():
    role=request.values.get('role','clerk')
    if role not in ROLES: abort(400)
    # The permanent database owner may assign rights to an explicitly selected account school.
    from user_management import school_filter
    sid=request.values.get('account_school',school()).strip()[:100] or school()
    modules=ROLES[role]
    people=users_collection.find({'$and':[{'role':role},school_filter(sid)]},{'username':1,'role':1})
    names=sorted({u['username'] for u in people if u.get('username') and not is_super(role,u['username'])})
    selected=request.values.get('username','')
    if selected and selected not in names: abort(404)
    if request.method=='POST':
        if not selected: abort(400)
        grants={m:[a for a in spec.split() if m+':'+a in request.form.getlist('grant')] for m,(_,spec) in modules.items()}
        grants={m:v if 'view' in v else [] for m,v in grants.items()}
        try:
            result = school_db.user_permissions.update_one({'school_id':sid,'username':selected,'role':role},{'$set':{'grants':grants,'updated_by':session['user'],'updated_at':datetime.now(IST).isoformat()}},upsert=True)
            if not result.acknowledged: raise RuntimeError('Unacknowledged write')
            flash('Permissions saved successfully.', 'permission_success')
        except (PyMongoError, RuntimeError):
            flash('Unable to save permissions. Please retry.', 'permission_error')
        return redirect(url_for('.permissions',role=role,username=selected,account_school=sid))
    session.setdefault('security_csrf',secrets.token_urlsafe(32))
    grants={m:[a for a in spec.split() if allowed(role,sid,selected,m,a)] for m,(_,spec) in modules.items()} if selected else {}
    return render_template('security_permissions.html',role=role,names=names,selected=selected,modules=modules,grants=grants,csrf=session['security_csrf'],account_school=sid)

@bp.get('/audit')
def events():
    # Database owner can review target changes from across schools.
    sid=request.args.get('school_id',school()).strip()[:100]
    q={'school_id':sid} if sid else {}
    for field in ('username','endpoint'):
        value=request.args.get(field,'').strip()[:128]
        if value: q[field]=value
    rows=list(school_db.audit_events.find(q).sort('_id',-1).limit(500))
    schools=sorted({str(x) for x in school_db.audit_events.distinct('school_id') if x}|{school()})
    return render_template('security_audit.html',rows=rows,schools=schools,selected_school=sid)

@bp.route('/my-account', methods=['GET','POST'])
def my_account():
    uid=super_identity()
    u=users_collection.find_one({'_id':uid,'role':'admin'})
    if not u: abort(403)
    session.setdefault('security_csrf',secrets.token_urlsafe(32))
    error=''
    if request.method=='POST':
        name=request.form.get('username','').strip()
        current=request.form.get('current_password','')
        password=request.form.get('new_password','')
        confirm=request.form.get('confirm_password','')
        if not check_password_hash(u['password_hash'],current): error='Current password is incorrect.'
        elif not re.fullmatch(r'[A-Za-z0-9_.-]{3,64}',name): error='Use 3 to 64 letters, numbers, dots, underscores or hyphens.'
        elif password != confirm: error='New passwords do not match.'
        elif password and (len(password)<9 or len(password)>12 or password!=password.strip()): error='Use 9 to 12 characters without leading or trailing spaces.'
        elif name==u['username'] and not password: error='No changes entered.'
        elif users_collection.find_one({'_id':{'$ne':uid},'username':{'$regex':'^'+re.escape(name)+'$','$options':'i'}}): error='Username already exists.'
        else:
            try:
                # Rotate the hash even on rename to invalidate existing mobile and web sessions.
                result=users_collection.update_one({'_id':uid,'username':u['username'],'password_hash':u['password_hash']},{'$set':{'username':name,'password_hash':generate_password_hash(password or current)}})
                if result.modified_count==1:
                    session.clear()
                    return render_template_string('''<main style="font:16px Arial;padding:30px"><h2>Account updated successfully.</h2><p>Please sign in with your updated credentials.</p><a target="_top" href="{{url_for('login')}}">Login again</a></main>''')
                error='Account changed. Please sign in again.'
            except PyMongoError: error='Unable to update account. Please retry.'
    return render_template('my_account.html',username=u['username'],csrf=session['security_csrf'],error=error)


# Register on the existing Super Admin-only blueprint.
from user_management import register_user_management
register_user_management(bp)
