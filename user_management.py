"""Super Admin user inventory and credential maintenance.

Registered on the existing security_admin blueprint; its before_request
enforces the permanent Super Admin identity and CSRF protection.
No password hashes or existing plaintext passwords are sent to the UI.
"""
import re
import secrets
import string
from datetime import datetime
from bson import ObjectId
from flask import (abort, current_app, flash, redirect, render_template,
                   request, session, url_for)
from pymongo.errors import PyMongoError, DuplicateKeyError
from werkzeug.security import check_password_hash, generate_password_hash
from db import school_db, users_collection, teachers_collection

ROLE_LABELS = {'admin':'Admin', 'teacher':'Teacher', 'clerk':'Clerk', 'parent':'Parent (legacy account)'}
STAFF_ROLES = ('admin', 'teacher', 'clerk')
PAGE_SIZE = 50
USER_FIELDS = {'username':1, 'role':1, 'school_id':1, 'active':1, 'status':1,
               'teacher_name':1, 'class_id':1, 'sec_id':1, 'last_login_ist':1,
               'adm_code':1}
STUDENT_FIELDS = {'adm_code':1, 'student_name':1, 'class':1, 'sec':1, 'school_id':1,
                  'academic_session':1, 'status':1}
PASSWORD_ALPHABET = string.ascii_letters + string.digits + '!@#$%&*'


class UserChangeError(Exception):
    pass


def object_id(value):
    if not ObjectId.is_valid(value):
        abort(404)
    return ObjectId(value)


def regex_name(value):
    return {'$regex': '^' + re.escape(value) + '$', '$options':'i'}


def effective_school(user):
    return user.get('school_id') or 'SCHOOL001'


def school_filter(sid):
    if sid == 'SCHOOL001':
        return {'$or':[{'school_id':sid}, {'school_id':None}, {'school_id':''}]}
    return {'school_id':sid}


def is_active(user):
    return user.get('active', True) is not False and str(user.get('status', '')).lower() not in ('inactive', 'disabled')


def new_password(parent=False):
    if parent:
        return str(100000 + secrets.randbelow(900000))
    while True:
        value = ''.join(secrets.choice(PASSWORD_ALPHABET) for _ in range(12))
        if any(c.islower() for c in value) and any(c.isupper() for c in value) and any(c.isdigit() for c in value) and any(c in '!@#$%&*' for c in value):
            return value


def password_from_form(parent=False):
    generated = request.form.get('action') == 'generate'
    password = new_password(parent) if generated else request.form.get('new_password', '')
    if not generated and password != request.form.get('confirm_password', ''):
        raise UserChangeError('New passwords do not match.')
    if parent:
        if not re.fullmatch(r'[0-9]{6}', password):
            raise UserChangeError('Parent password must be exactly 6 digits.')
    elif not 9 <= len(password) <= 12 or password != password.strip():
        raise UserChangeError('Staff password must contain 9 to 12 characters without leading or trailing spaces.')
    return password, generated


def verify_super_password(owner_id):
    # Re-authenticate for every credential or account-status change.
    owner = users_collection.find_one({'_id':owner_id, 'role':'admin'}, {'password_hash':1})
    try:
        current = request.form.get('current_password','')
        ok = owner and 0 < len(current) <= 512 and check_password_hash(owner.get('password_hash',''), current)
    except (ValueError, TypeError):
        ok = False
    if not ok:
        raise UserChangeError('Super Admin password is incorrect.')


def staff_target(oid, owner_id, mongo_session=None):
    opts = {'session':mongo_session} if mongo_session is not None else {}
    u = users_collection.find_one({'_id':oid, 'role':{'$in':STAFF_ROLES}}, **opts)
    if not u:
        raise UserChangeError('Staff account not found.')
    if u['_id'] == owner_id:
        raise UserChangeError('Super Admin is protected. Use My Account for your own credentials.')
    return u


def permission_filter(u):
    roles = [{'role':u['role']}]
    if u['role'] == 'clerk':
        roles.append({'role':{'$exists':False}})
    return {'school_id':effective_school(u), 'username':u['username'], '$or':roles}


def rename_staff(oid, name, owner_id):
    """Atomically move username-linked grants and linked teacher record.
    MongoDB Atlas/replica-set transactions are required; never partially rename.
    """
    if not re.fullmatch(r'[A-Za-z0-9_.-]{3,64}', name):
        raise UserChangeError('Use 3 to 64 letters, numbers, dots, underscores or hyphens.')

    def change(ms):
        opts = {'session':ms}
        u = staff_target(oid, owner_id, ms)
        if name == u['username']:
            raise UserChangeError('Username has not changed.')
        if users_collection.find_one({'_id':{'$ne':oid}, 'username':regex_name(name)}, {'_id':1}, **opts):
            raise UserChangeError('Username already exists.')
        # Keep a linked teacher personnel record in sync; do not touch employment status.
        linked = None
        if u['role'] == 'teacher':
            if u.get('teacher_id'):
                linked = teachers_collection.find_one({'_id':u['teacher_id']}, {'_id':1,'username':1,'school_id':1}, **opts)
                if not linked or effective_school(linked) != effective_school(u) or linked.get('username') != u['username']:
                    raise UserChangeError('Linked teacher record is inconsistent. Correct its mapping in Teachers & Staff first.')
            else:
                candidates = list(teachers_collection.find({'$and':[{'username':u['username']}, school_filter(effective_school(u))]}, {'_id':1,'username':1,'school_id':1}, **opts).limit(2))
                if len(candidates) > 1:
                    raise UserChangeError('Multiple linked teacher records found.')
                linked = candidates[0] if candidates else None
        clash = {'username':regex_name(name)}
        if linked:
            clash['_id'] = {'$ne':linked['_id']}
        if teachers_collection.find_one(clash, {'_id':1}, **opts):
            raise UserChangeError('Username already belongs to another teacher/staff record.')
        grants = school_db.user_permissions
        old_filter = permission_filter(u)
        grant_ids = [r['_id'] for r in grants.find(old_filter, {'_id':1}, **opts)]
        if grants.find_one({'school_id':effective_school(u), 'username':regex_name(name), '_id':{'$nin':grant_ids}}, {'_id':1}, **opts):
            raise UserChangeError('An existing permission record uses this username. Resolve it before renaming.')
        result = users_collection.update_one({'_id':oid,'username':u['username'],'role':u['role']},
            {'$set':{'username':name, 'auth_revision':secrets.token_hex(16)}}, **opts)
        if result.modified_count != 1:
            raise UserChangeError('Account changed. Reload and retry.')
        if linked:
            teacher_result = teachers_collection.update_one({'_id':linked['_id'],'username':u['username']}, {'$set':{'username':name}}, **opts)
            if teacher_result.modified_count != 1:
                raise UserChangeError('Teacher record changed. Reload and retry.')
        if grant_ids:
            grants.update_many({'_id':{'$in':grant_ids}}, {'$set':{'username':name}}, **opts)
        return u['username']

    try:
        with users_collection.database.client.start_session() as ms:
            return ms.with_transaction(change)
    except DuplicateKeyError:
        raise UserChangeError('Username already exists.')
    except PyMongoError:
        current_app.logger.exception('Atomic staff rename failed')
        raise UserChangeError('Unable to confirm rename. Reload before retrying. Username changes require a transaction-capable MongoDB deployment (Atlas or replica set).')


def active_parent_scope(sid):
    rows = list(school_db.academic_sessions.find({'school_id':sid,'status':'Active'}, {'start_year':1,'session_name':1}).limit(2))
    if len(rows) != 1:
        return None
    row = rows[0]
    yr = row.get('start_year')
    if type(yr) is not int or yr < 2027 or row.get('session_name') != f'{yr}-{yr+1}':
        return None
    return {'school_id':sid, 'academic_session':row['session_name'], 'status':'Active'}


def audit_change(owner, target, action, school_id, before=None, after=None):
    # Explicit target audit record; never log password or password hash.
    from security_admin import IST
    try:
        record = {'school_id':school_id, 'username':session.get('user'), 'role':'admin',
                  'endpoint':'security_admin.user_management', 'method':'POST','status':200,
                  'time_ist':datetime.now(IST).isoformat(timespec='seconds'), 'action':action,
                  'target_id':str(target), 'target_username':owner}
        if before is not None: record['previous_username'] = before
        if after is not None: record['new_username'] = after
        school_db.audit_events.insert_one(record)
    except PyMongoError:
        current_app.logger.exception('User management target audit failed')


def register_user_management(bp):
    from security_admin import super_admin, super_identity, school

    @bp.get('/users')
    def user_management():
        # The permanent Super Admin identity owns the database; only it can list all staff.
        if not super_admin(): abort(403)
        session.setdefault('security_csrf', secrets.token_urlsafe(32))
        q = request.args.get('q','').strip()[:100]
        role = request.args.get('role','all')
        if role not in ('all','admin','teacher','clerk','parent'): role = 'all'
        selected_school = request.args.get('school_id','').strip()[:100]
        status = request.args.get('status','all')
        if status not in ('all','active','inactive'): status='all'
        tab = request.args.get('tab','staff')
        if tab not in ('staff','parents'): tab='staff'
        page = max(1, min(request.args.get('page',1,type=int) or 1,10000))
        filters = []
        schools = sorted({str(s) for s in users_collection.distinct('school_id') if s} |
                         {str(s) for s in school_db.academic_sessions.distinct('school_id') if s} |
                         {school(),'SCHOOL001'})
        parent_scope = None
        if tab == 'parents':
            # Parent portal identity is admission code + current session, not staff username.
            selected_school = selected_school or school()
            if selected_school not in schools: abort(400)
            parent_scope = active_parent_scope(selected_school)
            if parent_scope is None:
                return render_template('security_users.html', rows=[], tab=tab, q=q,role=role,status=status,
                    selected_school=selected_school,schools=schools,page=1,pages=1,total=0,csrf=session['security_csrf'],
                    parent_session=None,owner_id=str(super_identity()),parent_unavailable=True)
            collection = school_db.student_sessions
            projection = STUDENT_FIELDS
            filters.append(parent_scope)
            if q: filters.append({'$or':[{'adm_code':{'$regex':re.escape(q),'$options':'i'}},{'student_name':{'$regex':re.escape(q),'$options':'i'}}]})
            sort = [('adm_code',1),('_id',1)]
        else:
            collection = users_collection
            projection = USER_FIELDS
            filters.append({'role':{'$in':list(ROLE_LABELS)}} if role=='all' else {'role':role})
            if selected_school:
                if selected_school not in schools: abort(400)
                filters.append(school_filter(selected_school))
            if q: filters.append({'$or':[{'username':{'$regex':re.escape(q),'$options':'i'}},{'teacher_name':{'$regex':re.escape(q),'$options':'i'}},{'adm_code':{'$regex':re.escape(q),'$options':'i'}}]})
            inactive={'$or':[{'active':False},{'status':{'$regex':'^(inactive|disabled)$','$options':'i'}}]}
            if status=='inactive': filters.append(inactive)
            elif status=='active': filters.append({'$nor':inactive['$or']})
            sort = [('username',1),('_id',1)]
        query = {'$and':filters}
        total = collection.count_documents(query)
        pages = max(1,(total+PAGE_SIZE-1)//PAGE_SIZE)
        page=min(page,pages)
        rows=list(collection.find(query,projection).sort(sort).skip((page-1)*PAGE_SIZE).limit(PAGE_SIZE))
        for r in rows:
            r['id']=str(r.pop('_id'))
            r['school_id']=effective_school(r)
            if tab=='staff':
                r['active_display']=is_active(r)
                r['role_display']=ROLE_LABELS.get(r['role'],r['role'])
        return render_template('security_users.html', rows=rows, tab=tab,q=q,role=role,status=status,
            selected_school=selected_school,schools=schools,page=page,pages=pages,total=total,
            csrf=session['security_csrf'],parent_session=parent_scope['academic_session'] if parent_scope else None,
            owner_id=str(super_identity()),parent_unavailable=False)

    @bp.route('/users/<uid>', methods=['GET','POST'])
    def manage_user(uid):
        if not super_admin(): abort(403)
        oid=object_id(uid); owner_id=super_identity()
        u=users_collection.find_one({'_id':oid,'role':{'$in':STAFF_ROLES}},USER_FIELDS)
        if not u: abort(404)
        if oid==owner_id: return redirect(url_for('.my_account'))
        session.setdefault('security_csrf',secrets.token_urlsafe(32))
        error=''
        if request.method=='POST':
            try:
                verify_super_password(owner_id)
                action=request.form.get('action')
                if action=='rename':
                    name=request.form.get('username','').strip()
                    old=rename_staff(oid,name,owner_id)
                    audit_change(name,oid,'rename_username',effective_school(u),old,name)
                    flash('Username updated. Existing sessions are no longer valid.','user_success')
                elif action in ('reset','generate','enable','disable'):
                    target=staff_target(oid,owner_id)
                    changes={'auth_revision':secrets.token_hex(16)}
                    generated=False
                    if action in ('reset','generate'):
                        password,generated=password_from_form()
                        changes['password_hash']=generate_password_hash(password)
                    else:
                        desired=action=='enable'
                        if is_active(target)==desired:
                            raise UserChangeError('Account is already '+('active.' if desired else 'inactive.'))
                        changes.update(active=desired,status='Active' if desired else 'Inactive')
                    result=users_collection.update_one({'_id':oid,'role':target['role'],'username':target['username']},
                        {'$set':changes})
                    if result.modified_count!=1: raise UserChangeError('Account changed. Reload and retry.')
                    audit_change(target['username'],oid,'reset_password' if action in ('reset','generate') else action,effective_school(target))
                    if generated:
                        return render_template('security_password_once.html',username=target['username'],password=password,
                            back=url_for('.manage_user',uid=uid))
                    flash('Password reset successfully. User must sign in again.' if action=='reset' else
                          ('User activated.' if action=='enable' else 'User disabled. Existing sessions are no longer valid.'),'user_success')
                else: abort(400)
                return redirect(url_for('.manage_user',uid=uid))
            except UserChangeError as exc:
                error=str(exc)
            except PyMongoError:
                current_app.logger.exception('Staff user change failed')
                error='Unable to save account change. Please retry.'
        return render_template('security_user_detail.html', user=u, uid=uid, active=is_active(u),
            role_label=ROLE_LABELS[u['role']], school_id=effective_school(u), csrf=session['security_csrf'],error=error)

    @bp.route('/parent-users/<uid>', methods=['GET','POST'])
    def manage_parent_user(uid):
        if not super_admin(): abort(403)
        oid=object_id(uid)
        sid=request.values.get('school_id',school()).strip()[:100]
        scope=active_parent_scope(sid)
        if scope is None: abort(409,description='Configure exactly one active academic session.')
        target=school_db.student_sessions.find_one({**scope,'_id':oid},STUDENT_FIELDS)
        if not target: abort(404)
        session.setdefault('security_csrf',secrets.token_urlsafe(32))
        error=''
        if request.method=='POST':
            try:
                if request.form.get('action') not in ('reset','generate'): abort(400)
                verify_super_password(super_identity())
                password,generated=password_from_form(parent=True)
                result=school_db.student_sessions.update_one({**scope,'_id':oid},
                    {'$set':{'password_hash':generate_password_hash(password)}})
                if result.modified_count!=1: raise UserChangeError('Student account changed. Reload and retry.')
                audit_change(target['adm_code'],oid,'reset_parent_password',sid)
                if generated:
                    return render_template('security_password_once.html',username=target['adm_code'],password=password,
                        back=url_for('.manage_parent_user',uid=uid,school_id=sid))
                flash('Parent password reset in the active student account.','user_success')
                return redirect(url_for('.manage_parent_user',uid=uid,school_id=sid))
            except UserChangeError as exc:
                error=str(exc)
            except PyMongoError:
                current_app.logger.exception('Parent password reset failed')
                error='Unable to reset password. Please retry.'
        return render_template('security_parent_user.html',student=target,uid=uid,school_id=sid,
            csrf=session['security_csrf'],error=error)
