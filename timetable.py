from flask import Blueprint, request, session, abort, render_template, redirect, url_for
from db import school_db as db, teachers_collection
from fee_entry import scope
from datetime import date, time
import secrets

timetable_bp=Blueprint('timetable_bp',__name__)
PAGES={'dashboard':'Dashboard','period':'Period Master','subject':'Subject Master','mapping':'Teacher Mapping','create':'Create Timetable','modify':'Modify Timetable','class':'Class Timetable','teacher':'Teacher Timetable','free':'Free Periods','substitute':'Substitute Teacher'}
DAYS=['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday']
@timetable_bp.before_request
def guard():
    if not session.get('user') or session.get('role')!='admin': abort(403)
    if request.method=='POST' and not secrets.compare_digest(session.get('tt_csrf','!'),request.form.get('csrf','')): abort(403)

@timetable_bp.route('/<page>',methods=['GET','POST'])
def view(page):
    if page not in PAGES: abort(404)
    k=scope(); sid=k['school_id']; yr=k['academic_session']; key=sid+':'+yr
    token=session.setdefault('tt_csrf',secrets.token_urlsafe(32))
    db.timetable_state.update_one({'_id':key},{'$setOnInsert':{'school_id':sid,'academic_session':yr,'rev':0,'periods':[],'subjects':[],'mappings':[],'slots':[],'subs':[]}},upsert=True)
    s=db.timetable_state.find_one({'_id':key}); error=''
    teachers={str(t['_id']):t.get('name','') for t in teachers_collection.find({'school_id':{'$in':[sid,'SCH001'] if sid=='SCHOOL001' else [sid]},'status':'Active','type':'Teacher'})}
    classes=sorted({str(x.get('class',''))+' / '+str(x.get('sec','')) for x in db.student_sessions.find({'school_id':sid,'academic_session':yr,'status':'Active'},{'class':1,'sec':1}) if x.get('class')})
    periods=s['periods']; subjects=s['subjects']; mappings=s['mappings']; slots=s['slots']; subs=s['subs']
    def v(n):
        x=request.form.get(n,'').strip()
        if not x or len(x)>120: raise ValueError('Invalid '+n)
        return x
    if request.method=='POST':
        try:
            if page=='period':
                name=v('period'); start=v('start'); end=v('end'); a=time.fromisoformat(start); b=time.fromisoformat(end)
                if a>=b or any(a<time.fromisoformat(p['end']) and b>time.fromisoformat(p['start']) for p in periods): raise ValueError('Period overlaps or invalid time')
                if any(p['name']==name for p in periods): raise ValueError('Duplicate period')
                periods.append(dict(name=name,start=start,end=end,break_time=request.form.get('break_time')=='1'))
            elif page=='subject':
                c=v('class'); subject=v('subject')
                if c not in classes or dict(class_name=c,subject=subject) in subjects: raise ValueError('Invalid or duplicate subject')
                subjects.append(dict(class_name=c,subject=subject))
            elif page=='mapping':
                c=v('class'); subject=v('subject'); teacher=v('teacher'); m=dict(class_name=c,subject=subject,teacher=teacher)
                if dict(class_name=c,subject=subject) not in subjects or teacher not in teachers or m in mappings: raise ValueError('Invalid or duplicate mapping')
                mappings.append(m)
            elif page in ('create','modify'):
                c=v('class'); day=v('day'); period=v('period'); subject=v('subject'); teacher=v('teacher')
                if day not in DAYS or not any(p['name']==period and not p['break_time'] for p in periods) or teacher not in teachers or dict(class_name=c,subject=subject,teacher=teacher) not in mappings: raise ValueError('Invalid allocation')
                old=next((x for x in slots if (x['class_name'],x['day'],x['period'])==(c,day,period)),None)
                if page=='create' and old or page=='modify' and not old: raise ValueError('Use correct create/modify option')
                if any(x is not old and (x['teacher'],x['day'],x['period'])==(teacher,day,period) for x in slots): raise ValueError('Teacher already booked')
                if old and any(x['class_name']==c and x['period']==period and date.fromisoformat(x['date']).strftime('%A')==day for x in subs): raise ValueError('Existing substitution must be resolved first')
                if any(x['teacher']==teacher and x['period']==period and date.fromisoformat(x['date']).strftime('%A')==day for x in subs): raise ValueError('Teacher has a substitution in this slot')
                if old: slots.remove(old)
                slots.append(dict(class_name=c,day=day,period=period,subject=subject,teacher=teacher))
            elif page=='substitute':
                d=date.fromisoformat(v('date')); c=v('class'); period=v('period'); teacher=v('teacher'); day=d.strftime('%A')
                if not date(int(yr[:4]),4,1)<=d<=date(int(yr[:4])+1,3,31): raise ValueError('Outside active session')
                old=next((x for x in slots if (x['class_name'],x['day'],x['period'])==(c,day,period)),None)
                if not old or teacher not in teachers or any(x['teacher']==teacher and x['day']==day and x['period']==period for x in slots) or any(x['date']==d.isoformat() and x['period']==period and (x['teacher']==teacher or x['class_name']==c) for x in subs): raise ValueError('Invalid or conflicting substitution')
                subs.append(dict(date=d.isoformat(),class_name=c,period=period,teacher=teacher,original=old['teacher']))
            else: abort(405)
            if not db.timetable_state.update_one({'_id':key,'rev':s['rev']},{'$set':{x:s[x] for x in ('periods','subjects','mappings','slots','subs')},'$inc':{'rev':1}}).modified_count: raise ValueError('Concurrent change; reload and retry')
            return redirect(url_for('.view',page=page,saved=1))
        except ValueError as e: error=str(e)
    rows=slots
    if page=='class': rows=[x for x in slots if x['class_name']==request.args.get('class','')]
    if page=='teacher': rows=[x for x in slots if x['teacher']==request.args.get('teacher','')]
    free=[n for t,n in teachers.items() if not any(x['teacher']==t and x['day']==request.args.get('day') and x['period']==request.args.get('period') for x in slots)] if request.args.get('day') in DAYS and any(p['name']==request.args.get('period') and not p['break_time'] for p in periods) else []
    return render_template('timetable.html',page=page,title=PAGES[page],token=token,error=error,year=yr,teachers=teachers,classes=classes,days=DAYS,periods=sorted(periods,key=lambda p:p['start']),subjects=subjects,mappings=mappings,rows=rows,subs=subs,free=free)
