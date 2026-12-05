import re
import os
import requests
from datetime import datetime, timedelta, timezone
from flask import Blueprint, request, session, jsonify
from db import master_collection, teachers_collection, tran_collection

ai_bp = Blueprint('ai_bp', __name__)

def money(n):
    return f'₹{n:,.2f}'

def answer(q, attendance):
    q = q.lower().strip()
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    school = session.get('school_id', 'SCHOOL001')
    # Legacy records without school_id belong to the default single-school database.
    scope = {'$or': [{'school_id': {'$in': ['SCHOOL001', 'SCH001']}}, {'school_id': {'$exists': False}}]} if school == 'SCHOOL001' else {'school_id': school}
    if re.search(r'fee|collection|fees|cash|online|fees? kitni', q):
        if re.search(r'pending|due|defaulter|month|yesterday|kal|november|december|april|may|june|july|august|september|october|january|february|march|class|last|previous|week|year|total fee|balance|baki', q):
            return 'Only today’s overall fee collection is supported in this version. Try: Today fee collection.'
        start = datetime.combine(today, datetime.min.time())
        end = start + timedelta(days=1)
        query = {'$and': [scope, {'$or': [{'date': {'$gte': start, '$lt': end}}, {'date': today.strftime('%d-%m-%Y')}, {'date': {'$regex': '^' + today.isoformat()}}], 'is_cancelled': {'$ne': True}, 'status': {'$nin': ['Cancelled', 'Canceled', 'Void', 'Reversed']}}]}
        cash = online = 0.0
        for t in tran_collection.find(query):
            value = next((t[k] for k in ('paid_amount','paid','amount') if t.get(k) not in (None,'')), 0)
            try: value = float(str(value).replace(',', '').replace('₹','').strip())
            except (ValueError, TypeError): continue
            if str(t.get('payment_mode','Cash')).strip().lower() == 'cash': cash += value
            else: online += value
        return f'Today’s fee collection ({today:%d-%m-%Y})\nCash: {money(cash)}\nOnline / non-cash: {money(online)}\nTotal: {money(cash+online)}'
    if 'attendance' in q or 'present' in q or 'absent' in q:
        if re.search(r'kal|yesterday|month|week|class|last|previous', q): return 'Only today’s overall attendance is supported.'
        student, staff = attendance(today)
        def fmt(name, d):
            return f'{name}\nTotal: {d["total"]}\nPresent: {d["P"]}\nAbsent: {d["A"]}\nLeave: {d["L"]}\nHalf day: {d["HD"]}\nHoliday: {d["H"]}\nUnmarked: {d["unmarked"]}'
        if 'staff' in q or 'teacher' in q: return fmt('Staff attendance', staff)
        return fmt('Student attendance', student)
    if re.search(r'class|strength', q):
        counts = {}
        for s in master_collection.find(scope, {'class':1,'class_id':1,'section':1,'sec':1,'sec_id':1}):
            cls = str(s.get('class') or s.get('class_id') or 'Unknown')
            sec = str(s.get('section') or s.get('sec') or s.get('sec_id') or '')
            key = (cls, sec)
            counts[key] = counts.get(key, 0) + 1
        return 'Class-wise student strength\n' + ('\n'.join(f'{c} {s}: {n}' for (c,s),n in sorted(counts.items())) or 'No students found.')
    if re.search(r'teacher|staff|employee', q):
        return f'Total teachers and staff records: {teachers_collection.count_documents(scope)}'
    if re.search(r'student|boys|girls|male|female|bach|ladk', q):
        total = master_collection.count_documents(scope)
        boys = master_collection.count_documents({'$and':[scope, {'gender':{'$regex':'^male$','$options':'i'}}]})
        girls = master_collection.count_documents({'$and':[scope, {'gender':{'$regex':'^female$','$options':'i'}}]})
        return f'Total students: {total}\nBoys: {boys}\nGirls: {girls}\nOther / unspecified: {total-boys-girls}'
    return 'Try: Today fee collection, Total students, Class-wise strength, Total staff, Student attendance, or Staff attendance.'

def generate_draft(q):
    key = os.getenv('GEMINI_API_KEY', '').strip()
    model = os.getenv('GEMINI_MODEL', 'gemini-2.5-flash').strip()
    if not key:
        return 'Generative AI is not configured. Set GEMINI_API_KEY. School data queries still work.'
    # Only generic drafting prompts are sent; never attach database records.
    if re.search(r'\d{5,}|@|aadhaar|aadhar|password|admission code|student name|phone number', q, re.I):
        return 'Please remove personal details and use placeholders before generating a draft.'
    if not re.fullmatch(r'[A-Za-z0-9._-]+', model):
        return 'Invalid GEMINI_MODEL configuration.'
    try:
        r = requests.post(
            f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',
            headers={'x-goog-api-key': key},
            json={'systemInstruction': {'parts': [{'text': 'Draft school notices, circulars and generic fee reminders only. Match the requested language. Use placeholders for names, dates and amounts not supplied. Never claim to access school records or send messages. Decline unrelated requests.'}]}, 'contents': [{'parts': [{'text': q}]}], 'generationConfig': {'maxOutputTokens': 1500}}, timeout=20)
        if not r.ok:
            return f'AI service unavailable (HTTP {r.status_code}). Check API key, model or quota.'
        parts = r.json().get('candidates', [{}])[0].get('content', {}).get('parts', [])
        result = '\n'.join(x.get('text', '') for x in parts if not x.get('thought'))
        return ('AI draft - review before sending:\n\n' + result) if result else 'No draft returned. Try again.'
    except (requests.RequestException, ValueError, IndexError, TypeError):
        return 'AI service unavailable. Please retry later.'


def register_ai(app, attendance):
    @ai_bp.post('/ask')
    def ask():
        if not session.get('user') or session.get('role') != 'admin':
            return jsonify(answer='Admin access required.'), 403
        data = request.get_json(silent=True)
        q = data.get('question') if isinstance(data, dict) else None
        if not isinstance(q, str) or not q.strip() or len(q)>300:
            return jsonify(answer='Enter a question of up to 300 characters.'), 400
        try:
            if data.get('mode') == 'draft':
                return jsonify(answer=generate_draft(q))
            return jsonify(answer=answer(q, attendance))
        except Exception:
            app.logger.exception('Assistant query failed')
            return jsonify(answer='Unable to retrieve data. Please try again.'), 503
    app.register_blueprint(ai_bp, url_prefix='/ai')
