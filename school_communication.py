from academic_scope import academic_scope
from datetime import datetime, timezone
from flask import Blueprint, request, jsonify, current_app, session, abort, render_template, redirect, url_for
from itsdangerous import URLSafeTimedSerializer
from bson import ObjectId
import secrets
import hmac

def school_id(student):
    return str(student.get('school_id') or 'SCHOOL001')

def stamp():
    return datetime.now(timezone.utc).isoformat()

def clean(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ''
from db import master_collection
communication_bp = Blueprint('school_communication', __name__)

@communication_bp.route('/communication', methods=['GET','POST'])
def manage():
    if session.get('role') != 'admin' or not session.get('user'):
        abort(403)
    school = session.get('school_id') or 'SCHOOL001'
    db = master_collection.database
    scope = academic_scope()
    roster = [s for s in db.student_sessions.find(dict(scope, status='Active'), {'adm_code':1,'student_name':1,'school_id':1,'class':1,'class_id':1}) if school_id(s)==school]
    students = {str(s['_id']):s for s in roster}
    selected = request.values.get('student', '')
    token = session.setdefault('communication_csrf', secrets.token_urlsafe(32))
    if request.method == 'POST':
        if not hmac.compare_digest(token, request.form.get('csrf','')):
            abort(403)
        action = request.form.get('action')
        body = clean(request.form.get('body'), 2000)
        if action == 'publish':
            kind = request.form.get('kind')
            title = clean(request.form.get('title'), 150)
            if kind not in ('notice','circular') or not title or not body:
                abort(400)
            db['school_announcements'].insert_one(dict(scope, kind=kind,title=title,body=body, **{'class':clean(request.form.get('class'),80)}, active=True,created=stamp()))
        elif action == 'archive':
            if not ObjectId.is_valid(request.form.get('id','')): abort(400)
            db['school_announcements'].update_one(dict(scope,_id=ObjectId(request.form['id'])), {'$set':{'active':False}})
        elif action == 'reply' and selected in students and body:
            db['school_messages'].insert_one(dict(scope,student_id=selected,body=body,sender='school',created=stamp(),read=False))
        else: abort(400)
        return redirect(url_for('school_communication.manage', student=selected))
    announcements = list(db['school_announcements'].find(dict(scope,active=True)).sort('created',-1).limit(200))
    messages = []
    if selected in students:
        query = dict(scope,student_id=selected)
        messages = list(db['school_messages'].find(query).sort('created',-1).limit(200))[::-1]
        db['school_messages'].update_many(dict(query,sender='parent',read=False),{'$set':{'read':True}})
    unread = {x['_id']:x['count'] for x in db['school_messages'].aggregate([{'$match':dict(scope,sender='parent',read=False)},{'$group':{'_id':'$student_id','count':{'$sum':1}}}])}
    return render_template('communication.html', students=students, selected=selected, announcements=announcements,messages=messages,csrf=token,unread=unread)


@communication_bp.route('/teacher-communication/<kind>', methods=['GET', 'POST'])
def teacher_communication(kind):
    if session.get('role') != 'teacher' or not session.get('teacher_logged_in') or not session.get('user'):
        abort(403)
    if kind not in ('notice', 'circular', 'chat'):
        abort(404)
    scope = academic_scope()
    school = scope['school_id']
    cls = str(session.get('teacher_class') or '').strip().casefold()
    sec = str(session.get('teacher_section') or '').strip().casefold()
    if not school or not cls or not sec:
        abort(403)
    db = master_collection.database
    token = session.setdefault('communication_csrf', secrets.token_urlsafe(32))
    students, announcements, messages = {}, [], []
    selected = request.form.get('student', '') if request.method == 'POST' else request.args.get('student', '')
    if kind == 'chat':
        for student in db.student_sessions.find(dict(scope, status='Active'), {'adm_code':1,'student_name':1,'school_id':1,'class':1,'class_id':1,'section':1,'sec':1,'sec_id':1}):
            if school_id(student) != school:
                continue
            if str(student.get('class') or student.get('class_id') or '').strip().casefold() != cls:
                continue
            if str(student.get('section') or student.get('sec') or student.get('sec_id') or '').strip().casefold() != sec:
                continue
            students[str(student['_id'])] = student
        if selected and selected not in students:
            abort(403)
        if request.method == 'POST':
            if not hmac.compare_digest(token, request.form.get('csrf', '')):
                abort(403)
            body = clean(request.form.get('body'), 2000)
            if not selected or not body:
                abort(400)
            db['school_messages'].insert_one(dict(scope, student_id=selected, body=body, sender='school', teacher_user=session['user'], created=stamp(), read=False))
            return redirect(url_for('school_communication.teacher_communication', kind='chat', student=selected))
        if selected:
            messages = list(db['school_messages'].find(dict(scope, student_id=selected)).sort('created', -1).limit(200))[::-1]
    else:
        if request.method == 'POST':
            abort(405)
        announcements = [a for a in db['school_announcements'].find(dict(scope, active=True, kind=kind)).sort('created', -1) if str(a.get('class') or '').strip().casefold() in ('', 'all', cls)][:200]
    return render_template('teacher_communication.html', kind=kind, students=students, selected=selected, announcements=announcements, messages=messages, csrf=token)
