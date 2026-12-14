import math, secrets
from flask import Blueprint, request, session, abort, render_template, redirect, url_for
from academic_scope import academic_scope
from db import master_collection
bp=Blueprint('exam_config',__name__)
EXAMS=['Unit Test 1','Unit Test 2','Half Yearly','Unit Test 3','Annual Exam']
SUBJECTS=['English','Hindi','Mathematics','Science','Social Science','Computer','General Knowledge']
CLASSES=['NURSERY','LKG','UKG','1st','2nd','3rd','4th','5th','6th','7th','8th','9th','10th','11th','12th']
def db(): return master_collection.database
def config(scope,cls=''):
    e=db().exam_configuration.find_one(dict(scope,kind='exams',class_id='')) or {}
    s=db().exam_configuration.find_one(dict(scope,kind='subjects',class_id=cls)) or {}
    return e.get('values',EXAMS),s.get('values',SUBJECTS)
def maximum(scope,cls,exam,subject):
    row=db().exam_configuration.find_one(dict(scope,kind='maximum',class_id=cls,exam=exam,subject=subject)) or {}
    value = row.get('value',100)
    return int(value) if float(value).is_integer() else value
@bp.route('/exam-config/<mode>',methods=['GET','POST'])
def index(mode):
    if session.get('role')!='admin' or not session.get('user'): abort(403)
    if mode not in ('exams','subjects','maximum'): abort(404)
    scope=academic_scope(); classes=list(dict.fromkeys(CLASSES+sorted(str(x) for x in db().student_sessions.distinct('class',scope) if x)))
    cls=request.values.get('class_id',classes[0]); exam=request.values.get('exam','')
    if cls not in classes: abort(400)
    exams,subjects=config(scope,cls); exam=exam or exams[0]
    if exam not in exams: abort(400)
    token=session.setdefault('exam_csrf',secrets.token_hex(24)); error=''
    if request.method=='POST':
        if not secrets.compare_digest(request.form.get('csrf',''),token): abort(403)
        if mode in ('exams','subjects'):
            values=list(dict.fromkeys(x.strip() for x in request.form.get('values','').splitlines() if x.strip()))
            if not values or len(values)>100 or any(len(x)>100 for x in values): abort(400)
            key=dict(scope,kind=mode,class_id=cls if mode=='subjects' else '')
            db().exam_configuration.update_one(key,{'$set':{'values':values}},upsert=True)
        else:
            values=[]
            for i,s in enumerate(subjects):
                try: v=float(request.form.get('max_'+str(i),''))
                except ValueError: abort(400)
                if not math.isfinite(v) or not 0<v<=10000 or not v.is_integer(): abort(400)
                v=int(v)
                if db().marks.find_one(dict(scope,**{'class':cls},exam=exam,subject=s,max_marks={'$ne':v})): error='Existing marks use a different maximum. Configuration not changed.'; break
                values.append((s,v))
            if not error:
                for s,v in values: db().exam_configuration.update_one(dict(scope,kind='maximum',class_id=cls,exam=exam,subject=s),{'$set':{'value':v}},upsert=True)
        if not error: return redirect(url_for('exam_config.index',mode=mode,class_id=cls,saved=1))
    return render_template('exam_config.html',mode=mode,classes=classes,cls=cls,exam=exam,exams=exams,subjects=subjects,maxima=[maximum(scope,cls,exam,s) for s in subjects],csrf=token,error=error,year=scope['academic_session'])
