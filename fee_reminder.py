import os, secrets, re
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode
from flask import Blueprint, request, session, abort, render_template, redirect, url_for
from db import master_collection
from fee_entry import MONTHS, month_detail, month_paid_map
from whatsapp_service import phone_number, send_template, configured

fee_reminder_bp = Blueprint('fee_reminder_bp', __name__)
logs = master_collection.database['fee_reminder_history']

def amounts(student, month):
    paid = month_paid_map(student['adm_code'], student)
    due = {m: round(max(month_detail(student,m)['total']-paid.get(m,0),0),2) for m in MONTHS}
    current = due[month]
    previous = round(sum(due[m] for m in MONTHS[:MONTHS.index(month)]),2)
    return current, previous, round(current+previous,2), 'Partial' if paid.get(month,0)>0 else 'Unpaid'

def row_for(s, month):
    current, previous, total, status = amounts(s,month)
    phone = phone_number(s.get('parent_whatsapp') or s.get('whatsapp') or s.get('contact') or s.get('mobile'))
    return dict(adm=str(s['adm_code']), name=s.get('student_name',''), father=s.get('father_name',''), cls=s.get('class',''), sec=s.get('sec',s.get('section','')), phone=phone, current=current, previous=previous,total=total,status=status, consent=s.get('whatsapp_opt_in') is True)

def message(r, month):
    link=os.getenv('PARENT_PORTAL_URL','').strip()
    return (f"Dear Parent,\nFee reminder for {r['name']} (Class {r['cls']}-{r['sec']}).\n{month} pending fee: Rs. {r['current']:.2f}\nPrevious pending fee: Rs. {r['previous']:.2f}\nTotal outstanding through {month}: Rs. {r['total']:.2f}\nKindly deposit the pending fee.\n" + (f'Parent Portal: {link}\n' if link else '') + 'School Administration')

@fee_reminder_bp.before_request
def protect():
    if not session.get('user') or session.get('role') not in ('admin','clerk'):
        abort(403)
    if request.method=='POST' and (not session.get('reminder_csrf') or not secrets.compare_digest(session['reminder_csrf'],request.form.get('csrf',''))):
        abort(403)

@fee_reminder_bp.route('/',methods=['GET','POST'])
def index():
    now=datetime.now(timezone(timedelta(hours=5,minutes=30)))
    month=request.values.get('month',MONTHS[(now.month-4)%12])
    if month not in MONTHS: abort(400)
    cls=request.values.get('cls',''); sec=request.values.get('sec',''); status=request.values.get('status','Both')
    students=list(master_collection.find({}))
    classes=sorted({str(s.get('class','')) for s in students if s.get('class')})
    sections=sorted({str(s.get('sec',s.get('section',''))) for s in students if s.get('sec',s.get('section'))})
    rows=[]
    for s in students:
        if not s.get('adm_code') or (cls and str(s.get('class'))!=cls) or (sec and str(s.get('sec',s.get('section','')))!=sec): continue
        r=row_for(s,month)
        if r['current']<=0 or (status!='Both' and r['status']!=status): continue
        r['message']=message(r,month); rows.append(r)
    session.setdefault('reminder_csrf',secrets.token_urlsafe(32))
    return render_template('fee_reminder.html',rows=rows,months=MONTHS,month=month,classes=classes,sections=sections,cls=cls,sec=sec,status=status,csrf=session['reminder_csrf'],api=configured(),history=list(logs.find().sort('_id',-1).limit(30)))

@fee_reminder_bp.post('/open')
def open_chat():
    month=request.form.get('month'); adm=request.form.get('adm')
    if month not in MONTHS: abort(400)
    s=master_collection.find_one({'adm_code':adm})
    if not s: abort(404)
    r=row_for(s,month)
    if not r['phone'] or r['current']<=0: abort(409,'No pending fee or valid number')
    logs.insert_one(dict(adm=adm,month=month,status='Chat opened (not confirmed sent)',at=datetime.now(timezone.utc),by=session['user']))
    return redirect('https://wa.me/'+r['phone']+'?'+urlencode({'text':message(r,month)}))

@fee_reminder_bp.post('/send')
def send():
    if session.get('role')!='admin' or not configured(): abort(403)
    month=request.form.get('month')
    if month not in MONTHS: abort(400)
    now=datetime.now(timezone(timedelta(hours=5,minutes=30)))
    for adm in set(request.form.getlist('adm')):
        s=master_collection.find_one({'adm_code':adm})
        if not s: continue
        r=row_for(s,month)
        if not r['consent'] or not r['phone'] or r['current']<=0: continue
        key=f"{now.date()}:{month}:{adm}"
        claim=logs.update_one({'_id':key},{'$setOnInsert':dict(adm=adm,month=month,status='Submitting',at=now,by=session['user'])},upsert=True)
        if not claim.upserted_id: continue
        ok, detail=send_template(r,month)
        logs.update_one({'_id':key},{'$set':{'status':'API accepted' if ok else 'Failed / check provider before retry','detail':detail}})
    return redirect(url_for('.index',month=month))
