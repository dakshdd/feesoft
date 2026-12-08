import secrets
import re
from datetime import datetime, timezone, timedelta
from flask import Blueprint, request, session, abort, redirect, url_for, render_template_string, jsonify
from db import master_collection, get_school
from academic_sessions import ensure_active_session
from app import planned_config, parent_print
from fee_entry import cents, gross_rows, ledger
from student_photo_store import save_photo

student_crud_bp = Blueprint('student_crud_bp', __name__)
FIELDS = [('student_name','Student Name'),('dob','Date of Birth'),('doa','Admission Date'),('gender','Gender'),('religion','Religion'),('catg','Category'),('blood_group','Blood Group'),('roll_no','Roll No.'),('aadhaar_no','Student Aadhaar'),('father_name','Father Name'),('father_occupation','Father Occupation'),('father_aadhaar','Father Aadhaar'),('father_salary','Father Salary'),('father_education','Father Education'),('mother_name','Mother Name'),('mother_occupation','Mother Occupation'),('mother_aadhaar','Mother Aadhaar'),('mother_salary','Mother Salary'),('mother_education','Mother Education'),('contact','Contact'),('alternate_contact','Alternate Contact'),('sibling_name','Sibling Name'),('sibling_class','Sibling Class'),('address','Address'),('bus_number','Bus Number')]

def context():
    if not session.get('user') or session.get('role') != 'admin': abort(403)
    db=master_collection.database
    sid=session.get('school_id') or 'SCHOOL001'
    active=ensure_active_session(db,sid)
    if active.get('start_year', 0) < 2027: abort(409)
    return db, {'school_id':sid,'academic_session':active['session_name']}

def find_student(adm_code):
    db,sc=context()
    return db.student_sessions.find_one({**sc,'status':'Active','adm_code':adm_code.strip().upper()})

def show(adm='', error='', printing=False):
    db,sc=context()
    s=find_student(adm) if adm else None
    heads,structures,transport,routes=planned_config(db,sc)
    return render_template_string(PAGE,s=s,adm=adm,error=error or ('Student not found' if adm and not s else ''),year=sc['academic_session'],fields=FIELDS,classes=sorted(set(structures)|({s['class']} if s else set())),csrf=session.setdefault('modify_csrf',secrets.token_urlsafe(32)),printing=printing,school=get_school(sc['school_id']) or {},updated=request.args.get('updated')=='1')

@student_crud_bp.get('/search')
def search_students():
    db,sc=context()
    q=request.args.get('q','').strip()[:100]
    if not q: return jsonify([])
    query={**sc,'status':'Active','$or':[{k:{'$regex':re.escape(q),'$options':'i'}} for k in ('adm_code','student_name')]}
    return jsonify([{k:str(x.get(k) or '') for k in ('adm_code','student_name','class','sec')} for x in db.student_sessions.find(query,{'adm_code':1,'student_name':1,'class':1,'sec':1}).limit(50)])

@student_crud_bp.route('/mastmodi/')
@student_crud_bp.route('/modify')
def modify_admission():
    return show(request.args.get('adm_code','').strip().upper())

@student_crud_bp.route('/update',methods=['POST'])
@student_crud_bp.route('/modify/update',methods=['POST'])
def update_admission():
    db,sc=context()
    if not secrets.compare_digest(session.get('modify_csrf','!'),request.form.get('csrf','')): abort(403)
    adm=request.form.get('adm_code','').strip().upper()
    old=find_student(adm)
    if not old: abort(404)
    try:
        if request.form.get('academic_session')!=sc['academic_session']: raise ValueError('Session changed. Reload the form.')
        update={k:request.form[k].strip() for k,_ in FIELDS if k in request.form}
        for k in ('father_salary','mother_salary'):
            if k in update: update[k]=cents(update[k])/100
        if request.form.get('record_version') != str(old.get('fee_version',0)): raise ValueError('Record changed. Reload and retry.')
        if not update.get('student_name'): raise ValueError('Student name required.')
        cls=request.form.get('class',''); sec=request.form.get('sec','')
        if sec not in ('A','B','C','D','E'): raise ValueError('Invalid section')
        update.update({'class':cls,'sec':sec})
        discount=cents(request.form.get('discount'))/100
        if cls!=old['class'] or discount!=old.get('discount',0):
            if old.get('fee_payments') or old.get('transport_monthly_due') is not None: raise ValueError('Fee or class changes are locked after payment history or scheduled transport changes. Profile edits remain available.')
            candidate=dict(old)
            if cls!=old['class']:
                heads,structures,transport,routes=planned_config(db,sc)
                if cls not in structures: raise ValueError('Configure class fee structure first.')
                fees={}
                for h in heads:
                    k=h['code']; amount=old.get('transport_charges',0) if k=='transport_fee' else structures[cls][k]
                    fees[k]={'name':h['name'],'amount':cents(amount)/100,'month_percent':h['month_percent']}
                candidate['fee_heads']=fees
            rows=gross_rows(candidate)
            fees={k:{**h,'annual':sum(r[k] for r in rows.values())/100} for k,h in candidate['fee_heads'].items()}
            gross=sum(sum(r.values()) for r in rows.values())/100
            if discount>gross: raise ValueError('Discount exceeds gross fee')
            update.update(fee_heads=fees,gross_fee=gross,discount=discount,total_fee=round(gross-discount,2))
            candidate.update(update)
            update['balance_fee']=sum(sum(r.values()) for r in ledger(candidate).values())/100
        upload=request.files.get('photo')
        if upload and upload.filename: update['photo']=save_photo(db.students_photos,upload,adm)
        elif request.form.get('remove_photo')=='1': update['photo']=None
        update['updated_at']=datetime.now(timezone.utc)
        update['updated_at_ist']=update['updated_at'].astimezone(timezone(timedelta(hours=5, minutes=30))).isoformat(timespec='seconds')
        version=old.get('fee_version')
        filt={**sc,'status':'Active','_id':old['_id'],'fee_version':version if version is not None else {'$exists':False}}
        result=db.student_sessions.update_one(filt,{'$set':update,'$inc':{'fee_version':1}})
        if not result.matched_count: raise ValueError('Record changed. Reload and retry.')
        return redirect(url_for('.modify_admission',adm_code=adm,updated=1))
    except (ValueError,KeyError,ArithmeticError,TypeError) as e:
        return show(adm,str(e)),400

@student_crud_bp.route('/print/<adm_code>')
def print_admission(adm_code):
    student = find_student(adm_code)
    if not student: abort(404)
    return parent_print(student)

@student_crud_bp.route('/')
@student_crud_bp.route('/home')
def home(): return redirect(url_for('.modify_admission'))

PAGE='''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{font:14px Arial;background:#edf2f8;color:#26364a}main{max-width:1100px;margin:24px auto;background:white;padding:24px;border-radius:12px}h2,h3{color:#164879}h3{background:#eaf2fc;padding:10px}.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}label{display:block;font-weight:bold}input,select{box-sizing:border-box;width:100%;padding:9px;border:1px solid #bbc9da;border-radius:5px}button,.btn{display:inline-block;background:#1765ad;color:white;padding:10px 16px;border:0;border-radius:5px;text-decoration:none;margin:8px 0}table{width:100%;border-collapse:collapse}td,th{padding:8px;border:1px solid #ddd;text-align:left}.err{color:#a11}.ok{color:#187644}@media(max-width:650px){.grid{grid-template-columns:1fr 1fr}}.print-value{display:block;font-weight:normal;padding:4px 0;overflow-wrap:anywhere} @page{size:A4;margin:9mm}@media print{h2{font-size:16px;margin:4px 0}h3{font-size:12px;margin:5px 0;padding:3px}body{font-size:10px}.grid{grid-template-columns:repeat(3,minmax(0,1fr));gap:4px}td,th{padding:3px}label{break-inside:avoid} .no-print,button{display:none!important}body{background:white}main{margin:0;padding:0}input,select{border:0}}
</style></head><body><main><h2>{{school.school_name or school.name or 'School'}}</h2><h2>{{'Student Registration Form' if printing else 'Modify Student Admission'}}</h2><p>Academic Session: {{year}}</p>
{% if not printing %}<form class="no-print" method="get" action="{{url_for('.modify_admission')}}"><input name="adm_code" value="{{adm}}" id="studentSearch" placeholder="Admission Code or Student Name" autocomplete="off" required><button>Find Student</button><select id="searchResults" size="4" hidden aria-label="Matching students"></select><small id="searchStatus" role="status"></small></form><script>
(()=>{const input=document.getElementById('studentSearch'),list=document.getElementById('searchResults'),status=document.getElementById('searchStatus');let timer,seq=0;input.addEventListener('input',()=>{clearTimeout(timer);const id=++seq,q=input.value.trim();list.replaceChildren();list.hidden=true;status.textContent='';if(!q)return;timer=setTimeout(async()=>{try{const u=new URL({{url_for('.search_students')|tojson}},location.origin);u.searchParams.set('q',q);const r=await fetch(u,{cache:'no-store'});if(!r.ok)throw Error();const data=await r.json();if(id!==seq)return;for(const x of data)list.add(new Option(x.adm_code+' | '+x.student_name+' | '+x.class+' '+x.sec,x.adm_code));list.selectedIndex=-1;list.hidden=!data.length;status.textContent=data.length?'Select a student':'No student found';}catch(e){if(id===seq)status.textContent='Search failed. Retry.';}},250);});list.addEventListener('change',()=>{if(list.value){input.value=list.value;input.form.submit();}});})();</script>{% endif %}
{% if error %}<p class="err">{{error}}</p>{% endif %}{% if updated %}<p class="ok">Student updated successfully.</p>{% endif %}
{% if s %}<p>Admission No: <b>{{s.adm_code}}</b></p><form method="post" enctype="multipart/form-data" action="{{url_for('.update_admission')}}"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="adm_code" value="{{s.adm_code}}"><input type="hidden" name="academic_session" value="{{year}}"><input type="hidden" name="record_version" value="{{s.get('fee_version',0)}}">
{% if s.photo %}<img width="100" height="120" style="object-fit:cover" onerror="this.style.display='none'" src="{{url_for('master_bp.student_photo',adm_code=s.adm_code)}}">{% endif %}{% if not printing %}<div class="no-print"><label>Change Photo<input type="file" name="photo" accept="image/jpeg,image/png,image/webp"></label><label><input style="width:auto" type="checkbox" name="remove_photo" value="1"> Remove photo</label></div>{% endif %}
{% set choices={'gender':['Male','Female','Other'],'religion':['Hindu','Sikh','Muslim','Christian','Jain','Buddhist','Other'],'catg':['General','OBC','SC','ST','EWS','Other']} %}
{% macro field(k,label) %}{% set val=s.get(k,'') %}<label>{{label}}{% if printing %}<span class="print-value">{{val if val is not none else ''}}</span>{% elif k in choices %}<select name="{{k}}"><option value="">Select</option>{% if val and val not in choices[k] %}<option selected>{{val}}</option>{% endif %}{% for opt in choices[k] %}<option {% if opt==val %}selected{% endif %}>{{opt}}</option>{% endfor %}</select>{% else %}<input name="{{k}}" value="{{val if val is not none else ''}}" {% if k in ['dob','doa'] and (not val or (val|string|length==10 and (val|string)[4]=='-')) %}type="date"{% endif %} {% if k=='student_name' %}required{% endif %}>{% endif %}</label>{% endmacro %}
{% for group in ['Student Details','Father Details','Mother Details','Contact & Other Details'] %}<h3>{{group}}</h3><div class="grid">{% for k,label in fields %}{% if (group=='Father Details' and k.startswith('father_')) or (group=='Mother Details' and k.startswith('mother_')) or (group=='Contact & Other Details' and k in ['contact','alternate_contact','sibling_name','sibling_class','address','bus_number']) or (group=='Student Details' and not k.startswith('father_') and not k.startswith('mother_') and k not in ['contact','alternate_contact','sibling_name','sibling_class','address','bus_number']) %}{{field(k,label)}}{% endif %}{% endfor %}</div>{% endfor %}<h3>Class & Section</h3><div class="grid"><label>Class<select name="class" {% if printing %}disabled{% endif %}>{% for c in classes %}<option {% if c==s.class %}selected{% endif %}>{{c}}</option>{% endfor %}</select></label><label>Section<select name="sec" {% if printing %}disabled{% endif %}>{% for c in ['A','B','C','D','E'] %}<option {% if c==s.sec %}selected{% endif %}>{{c}}</option>{% endfor %}</select></label></div>
<h3>Fee Structure (₹)</h3><table><tr><th>Head</th><th>Rate</th><th>Annual</th></tr>{% for k,h in s.get('fee_heads',{}).items() %}<tr><td>{{h.name}}</td><td>{{h.amount}}</td><td>{{h.annual}}</td></tr>{% endfor %}</table><p>Transport: {{s.transport_stand or 'NIL'}} — {{s.transport_charges or 0}}</p><div class="grid"><label>Discount<input type="number" min="0" step="0.01" name="discount" value="{{s.discount or 0}}" {% if printing %}readonly{% endif %}></label><label>Total Fee<input readonly value="{{s.total_fee}}"></label><label>Paid Fee<input readonly value="{{s.paid_fee or 0}}"></label><label>Balance<input readonly value="{{s.balance_fee}}"></label></div>
{% if not printing %}<p>Class changes use configured fee rates. Payment history is preserved. Transport changes are handled separately.</p><button>Update Admission</button> <a class="btn" target="_blank" href="{{url_for('.print_admission',adm_code=s.adm_code)}}">Print Form</a>{% else %}<p>Parent Signature: __________________ &nbsp; Principal Signature: __________________</p><button type="button" onclick="window.print()">Print</button>{% endif %}</form>{% endif %}</main></body></html>'''
