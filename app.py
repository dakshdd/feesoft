import os
import json
import secrets
import string
from datetime import datetime
from flask import Blueprint, Flask, request, render_template_string, redirect, url_for, flash
from pymongo import ASCENDING, ReturnDocument
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash
from db import master_collection, counters_collection, transport_collection, tran_collection, school_collection
from flask import session, abort
from student_photo_store import save_photo, photo_response
photos = master_collection.database["students_photos"]
master_bp = Blueprint("master_bp", __name__)
app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev-secret")
if counters_collection.count_documents({"_id": "adm_code"}) == 0:
    counters_collection.insert_one({"_id": "adm_code", "seq": 0})
master_collection.create_index([("adm_code", ASCENDING)], unique=True)
UPLOAD_FOLDER = "static/uploads"
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
# ================= FEE DATA =================


def load_fee_data():
    try:
        with open("fee_data.json", "r", encoding="utf-8") as f:
            data = json.load(f)
        for x in data.values():
            x.pop("examination", None)
            x.setdefault("admission", 0)
            x.setdefault("annual", 0)
            x.setdefault("tuition", 0)
        return data
    except:
        return {}


# ================= ADMISSION FORM =================
FORM_HTML = '\n<!DOCTYPE html>\n<html>\n<head>\n<title>New Admission</title>\n<meta name="viewport" content="width=device-width,initial-scale=1">\n<style>\n*{box-sizing:border-box}\nbody{font-family:Arial,sans-serif;background:linear-gradient(135deg,#eaf1fb,#f7f9fc);margin:0;padding:28px 16px;color:#243247}\n.box{max-width:1120px;margin:auto;background:#fff;padding:30px;border-radius:18px;box-shadow:0 12px 40px #17365d18;border:1px solid #e7edf5}\n.form-head{display:flex;align-items:center;gap:14px;padding-bottom:18px;margin-bottom:22px;border-bottom:1px solid #e8edf4}\n.head-icon{width:52px;height:52px;border-radius:15px;background:#eaf2ff;display:grid;place-items:center;font-size:27px}\nh2{color:#17365d;margin:0;font-size:25px}.sub{color:#718096;font-size:13px;margin:5px 0 0}\n.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:15px}\n.field label{display:block;font-weight:700;font-size:12px;color:#46566d;margin-bottom:7px;letter-spacing:.2px}\ninput,select{width:100%;padding:11px 12px;border:1px solid #d8e0eb;border-radius:9px;background:#fbfcfe;color:#26364b;font-size:14px;outline:none;transition:.2s}\ninput:focus,select:focus{border-color:#3977c9;background:#fff;box-shadow:0 0 0 3px #3977c91a}\n.full{grid-column:1/-1}\n.section-title{grid-column:1/-1;margin:17px 0 0;padding:11px 14px;background:#f0f5fc;border-left:4px solid #2d65a5;border-radius:8px;color:#17365d;font-weight:700;font-size:14px}\n.parent-wrap{grid-column:1/-1;display:grid;grid-template-columns:1fr 1fr;gap:15px}\n.parent-card{padding:17px;border:1px solid #e0e8f2;border-radius:13px;background:#fcfdff}\n.parent-card h3{margin:0 0 14px;color:#17365d;font-size:15px;display:flex;align-items:center;gap:8px}\n.parent-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}\n.parent-grid .field:first-child{grid-column:1/-1}\n.save-row{grid-column:1/-1;margin-top:12px}\nbutton{background:linear-gradient(135deg,#17365d,#2868a8);color:white;border:0;padding:13px 25px;border-radius:9px;cursor:pointer;font-weight:700;font-size:14px;box-shadow:0 5px 12px #17365d25}\nbutton:hover{filter:brightness(1.08);transform:translateY(-1px)}\n.photo-preview{display:none;width:100px;height:110px;object-fit:cover;margin-top:9px;border:1px solid #d5deea;border-radius:10px}\n@media(max-width:760px){body{padding:12px}.box{padding:18px}.grid{grid-template-columns:1fr 1fr}.parent-wrap{grid-template-columns:1fr}.section-title{grid-column:1/-1}}\n@media(max-width:480px){.grid,.parent-grid{grid-template-columns:1fr}.parent-grid .field:first-child{grid-column:auto}.full{grid-column:1/-1}.form-head{align-items:flex-start}.box{padding:15px}}\n</style>\n</head>\n<body>\n<div class="box">\n<div class="form-head"><div class="head-icon">🎓</div><div><h2>New Student Admission</h2><p class="sub">Enter student, parent and fee information</p></div></div>\n{% if upcoming %}<p>Upcoming session: {% for a in upcoming %}<a href="{{url_for(\'master_bp.planned_admission\',academic_session=a.session_name)}}">{{a.session_name}} New Admission</a> &nbsp; {% endfor %}</p>{% endif %}\n<form method="post"\naction="{{ url_for(\'master_bp.save_master\') }}"\nenctype="multipart/form-data">\n<div class="grid">\n<div class="section-title">👨\u200d🎓 Student Information</div>\n<!-- NAME -->\n<div class="field">\n<label>Student Name</label>\n<input name="student_name" required>\n</div>\n<!-- PHOTO AFTER NAME -->\n<div class="field">\n<label>Student Photo</label>\n<input type="file" id="photo" name="photo" accept="image/*">\n<img id="photoPreview" class="photo-preview">\n</div>\n<div class="field">\n<label>Class</label>\n<select id="class" name="class" required>\n<option value="">-- Select Class --</option>\n{% for c in fee_data %}\n<option value="{{ c }}">{{ c }}</option>\n{% endfor %}\n</select>\n</div>\n<div class="field">\n<label>Section</label>\n<select name="sec" required>\n<option value="">-- Select Section --</option>\n<option>A</option>\n<option>B</option>\n<option>C</option>\n</select>\n</div>\n<div class="field">\n<label>Category</label>\n<select name="catg">\n<option value="">-- Select Category --</option>\n<option>GEN</option>\n<option>OBC</option>\n<option>SC</option>\n<option>ST</option>\n</select>\n</div>\n<div class="field">\n<label>Gender</label>\n<select name="gender">\n<option value="">-- Select Gender --</option>\n<option>Male</option>\n<option>Female</option>\n<option>Other</option>\n</select>\n</div>\n<div class="field">\n<label>Date of Admission</label>\n<input type="date" name="doa">\n</div>\n<div class="field">\n<label>Contact</label>\n<input name="contact">\n</div>\n<div class="field">\n<label>Date of Birth</label>\n<input type="date" name="dob">\n</div>\n<div class="field">\n<label>Roll No.</label>\n<input name="roll_no">\n</div>\n<div class="field">\n<label>Student Aadhaar Number</label>\n<input name="aadhaar_no" inputmode="numeric" maxlength="12" pattern="[0-9]{12}" title="Enter 12 digit Aadhaar number">\n</div>\n<div class="field">\n<label>Religion</label>\n<select name="religion">\n<option value="">-- Select Religion --</option>\n<option>Hindu</option>\n<option>Sikh</option>\n<option>Muslim</option>\n<option>Christian</option>\n<option>Jain</option>\n<option>Other</option>\n</select>\n</div>\n<div class="field">\n<label>Bus Number</label>\n<input name="bus_number">\n</div>\n<div class="section-title">👪 Parent / Guardian Details</div>\n<div class="parent-wrap">\n<div class="parent-card">\n<h3>👨 Father Details</h3>\n<div class="parent-grid">\n<div class="field"><label>Father Name</label><input name="father_name"></div>\n<div class="field"><label>Occupation</label><input name="father_occupation"></div>\n<div class="field"><label>Aadhaar Number</label><input name="father_aadhaar" inputmode="numeric" maxlength="12" pattern="[0-9]{12}" title="Enter 12 digit Aadhaar number"></div>\n<div class="field"><label>Monthly Salary</label><input name="father_salary" type="number" min="0" step="0.01"></div>\n<div class="field"><label>Education</label><input name="father_education"></div>\n</div>\n</div>\n<div class="parent-card">\n<h3>👩 Mother Details</h3>\n<div class="parent-grid">\n<div class="field"><label>Mother Name</label><input name="mother_name"></div>\n<div class="field"><label>Occupation</label><input name="mother_occupation"></div>\n<div class="field"><label>Aadhaar Number</label><input name="mother_aadhaar" inputmode="numeric" maxlength="12" pattern="[0-9]{12}" title="Enter 12 digit Aadhaar number"></div>\n<div class="field"><label>Monthly Salary</label><input name="mother_salary" type="number" min="0" step="0.01"></div>\n<div class="field"><label>Education</label><input name="mother_education"></div>\n</div>\n</div>\n</div>\n<div class="section-title">👧 Sibling Details</div>\n<div class="field">\n<label>Sibling Name</label>\n<input name="sibling_name">\n</div>\n<div class="field">\n<label>Sibling Class</label>\n<input name="sibling_class">\n</div>\n<div class="section-title">📍 Address</div>\n<div class="field full">\n<label>Address</label>\n<input name="address">\n</div>\n<div class="section-title">💰 Fee Structure</div>\n<div class="field">\n<label>Admission Fee</label>\n<input id="admission_fee" name="admission_fee" type="number" value="0">\n</div>\n<div class="field">\n<label>Annual Fee</label>\n<input id="annual_fee" name="annual_fee" type="number" value="0">\n</div>\n<div class="field">\n<label>Development Fee</label>\n<input id="devl_fee" name="devl_fee" type="number" value="0">\n</div>\n<div class="field">\n<label>Monthly Tuition Fee</label>\n<input id="tuition_fee" name="tuition_fee" type="number" value="0">\n</div>\n<div class="field">\n<label>Discount (On Tuition)</label>\n<input id="discount" name="discount" type="number" value="0">\n</div>\n<div class="field">\n<label>Transport Stand</label>\n<select id="stand" name="transport_stand">\n<option value="NIL">-- No Transport --</option>\n{% for t in transports %}\n<option value="{{ t.stand }}" data-charge="{{ t.charges }}">\n{{ t.stand }} - ₹{{ t.charges }}\n</option>\n{% endfor %}\n</select>\n</div>\n<div class="field">\n<label>Transport Charges</label>\n<input id="transport_charges" name="transport_charges" type="number" value="0">\n</div>\n<div class="field">\n<label>E-Class Monthly</label>\n<input name="eclass" type="number" value="0">\n</div>\n<div class="field">\n<label>Science Monthly</label>\n<input name="science" type="number" value="0">\n</div>\n<div class="field">\n<label>Computer Monthly</label>\n<input name="computer" type="number" value="0">\n</div>\n<div class="field">\n<label>KGarten Monthly</label>\n<input name="kgarten" type="number" value="0">\n</div>\n<div class="field">\n<label>Fee Total</label>\n<input id="total_fee" readonly>\n</div>\n<div class="save-row">\n{% if module_allowed(\'master_bp\',\'add\') %}<button type="submit">💾 Save Admission</button>{% else %}<p>View only — saving is not permitted.</p>{% endif %}\n</div>\n</div>\n</form>\n</div>\n<script>\nconst feeData={{ fee_data|tojson }};\nconst cls=document.getElementById("class");\nconst discount=document.getElementById("discount");\nconst stand=document.getElementById("stand");\nconst photo=document.getElementById("photo");\nconst preview=document.getElementById("photoPreview");\nfunction tuition(){\n    let f=feeData[cls.value];\n    if(!f)return;\n    let t=Number(f.tuition)||0;\n    let d=Number(discount.value)||0;\n    document.getElementById("tuition_fee").value=Math.max(t-d,0);\n    total();\n}\nfunction total(){\n    let a=+document.getElementById("admission_fee").value||0;\n    let y=+document.getElementById("annual_fee").value||0;\n    let d=+document.getElementById("devl_fee").value||0;\n    let t=+document.getElementById("tuition_fee").value||0;\n    let tr=+document.getElementById("transport_charges").value||0;\n    let ec=+document.querySelector(\'[name="eclass"]\').value||0;\n    let sc=+document.querySelector(\'[name="science"]\').value||0;\n    let co=+document.querySelector(\'[name="computer"]\').value||0;\n    let kg=+document.querySelector(\'[name="kgarten"]\').value||0;\n    document.getElementById("total_fee").value=\n        a+y+d*12+t*12+tr*10.5+ec*12+sc*12+co*12+kg*12;\n}\ncls.addEventListener("change",()=>{\n    let f=feeData[cls.value];\n    if(!f)return;\n    document.getElementById("admission_fee").value=f.admission||0;\n    document.getElementById("annual_fee").value=f.annual||0;\n    document.getElementById("devl_fee").value=f.development||0;\n    tuition();\n});\ndiscount.addEventListener("input",tuition);\nstand.addEventListener("change",function(){\n    document.getElementById("transport_charges").value=\n        this.options[this.selectedIndex].dataset.charge||0;\n    total();\n});\ndocument.querySelectorAll(\'input[type="number"]\').forEach(x=>{\n    x.addEventListener("input",total);\n});\n/* PHOTO PREVIEW */\nphoto.addEventListener("change",function(){\n    let file=this.files[0];\n    if(!file){\n        preview.src="";\n        preview.style.display="none";\n        return;\n    }\n    if(!file.type.startsWith("image/")){\n        alert("Please select an image file.");\n        this.value="";\n        preview.src="";\n        preview.style.display="none";\n        return;\n    }\n    let reader=new FileReader();\n    reader.onload=e=>{\n        preview.src=e.target.result;\n        preview.style.display="block";\n    };\n    reader.readAsDataURL(file);\n});\ntotal();\n</script>\n</body>\n</html>\n'
# ================= FORM =================


@master_bp.route("/", methods=["GET"])
def index():
    if not session.get("user") or session.get("role") not in ("admin", "clerk"):
        abort(403)
    return redirect(url_for("master_bp.planned_admission"))

# ================= SAVE =================


@master_bp.route("/save", methods=["POST"])
def save_master():
    return "Current-session admission is closed. Use New Admission for 2027-28.", 409

def legacy_save_master():
    r = counters_collection.find_one_and_update(
        {"_id": "adm_code"},
        {"$inc": {"seq": 1}},
        return_document=ReturnDocument.AFTER
    )
    adm_code = f"ADM-{r['seq']:04d}"
    # PASSWORD
    password = "".join(
        secrets.choice(string.ascii_letters+string.digits)
        for _ in range(6)
    )
    # PHOTO
    photo_path = None
    photo = request.files.get("photo")
    if photo and photo.filename:
        try:
            photo_path = save_photo(photos, photo, adm_code)
        except ValueError as exc:
            return str(exc), 400

    def num(x):
        try:
            return float(request.form.get(x, 0) or 0)
        except:
            return 0
    student_name = request.form.get("student_name", "").strip()
    class_name = request.form.get("class", "").strip()
    sec = request.form.get("sec", "").strip()
    catg = request.form.get("catg", "").strip()
    gender = request.form.get("gender", "").strip()
    father = request.form.get("father_name", "").strip()
    mother = request.form.get("mother_name", "").strip()
    address = request.form.get("address", "").strip()
    contact = request.form.get("contact", "").strip()
    dob = request.form.get("dob", "").strip()
    roll_no = request.form.get("roll_no", "").strip()
    aadhaar_no = request.form.get("aadhaar_no", "").strip()
    religion = request.form.get("religion", "").strip()
    bus_number = request.form.get("bus_number", "").strip()
    father_occupation = request.form.get("father_occupation", "").strip()
    father_aadhaar = request.form.get("father_aadhaar", "").strip()
    father_salary = num("father_salary")
    father_education = request.form.get("father_education", "").strip()
    mother_occupation = request.form.get("mother_occupation", "").strip()
    mother_aadhaar = request.form.get("mother_aadhaar", "").strip()
    mother_salary = num("mother_salary")
    mother_education = request.form.get("mother_education", "").strip()
    sibling_name = request.form.get("sibling_name", "").strip()
    sibling_class = request.form.get("sibling_class", "").strip()
    doa = request.form.get("doa", "").strip()
    if doa:
        try:
            doa = datetime.strptime(
                doa, "%Y-%m-%d"
            ).strftime("%d-%m-%Y")
        except:
            pass
    admission_fee = num("admission_fee")
    annual_fee = num("annual_fee")
    devl_monthly = num("devl_fee")
    tuition_fee = num("tuition_fee")
    discount = num("discount")
    transport_stand = request.form.get(
        "transport_stand", "NIL"
    ).strip()
    transport_charges = num("transport_charges")
    eclass_monthly = num("eclass")
    science_monthly = num("science")
    computer_monthly = num("computer")
    kgarten_monthly = num("kgarten")
    tuition_total = tuition_fee*12
    devl_fee = devl_monthly*12
    transport_total = transport_charges*10.5
    eclass = eclass_monthly*12
    science = science_monthly*12
    computer = computer_monthly*12
    kgarten = kgarten_monthly*12
    total_fee = (
        admission_fee +
        annual_fee +
        devl_fee +
        tuition_total +
        transport_total +
        eclass +
        science +
        computer +
        kgarten
    )
    # SAME DB STRUCTURE AS YOUR EXISTING DATA
    doc = {
        "adm_code": adm_code,
        "student_name": student_name,
        "class": class_name,
        "sec": sec,
        "catg": catg,
        "gender": gender,
        "father_name": father,
        "mother_name": mother,
        "address": address,
        "contact": contact,
        "doa": doa,
        "dob": dob,
        "roll_no": roll_no,
        "aadhaar_no": aadhaar_no,
        "religion": religion,
        "bus_number": bus_number,
        "father_occupation": father_occupation,
        "father_aadhaar": father_aadhaar,
        "father_salary": father_salary,
        "father_education": father_education,
        "mother_occupation": mother_occupation,
        "mother_aadhaar": mother_aadhaar,
        "mother_salary": mother_salary,
        "mother_education": mother_education,
        "sibling_name": sibling_name,
        "sibling_class": sibling_class,
        "photo": photo_path,
        "transport_stand": transport_stand,
        "transport_charges": transport_charges,
        "admission_fee": admission_fee,
        "annual_fee": annual_fee,
        "devl_fee": devl_fee,
        "discount": discount,
        "tuition_fee": tuition_fee,
        "tuition_total": tuition_total,
        "transport_total": transport_total,
        "total_fee": total_fee,
        "paid_fee": 0,
        "balance_fee": total_fee,
        "password_hash": generate_password_hash(password),
        "eclass": eclass,
        "science": science,
        "computer": computer,
        "kgarten": kgarten,
        "april_status": "Unpaid",
        "may_status": "Unpaid",
        "june_status": "Unpaid",
        "july_status": "Unpaid",
        "created_at": datetime.now()
    }
    master_collection.insert_one(doc)
    # PASSWORD DB MEIN HASH HAI,
    # ORIGINAL PASSWORD SIRF CURRENT RESPONSE FLOW MEIN PASS HOGA
    return redirect(
        url_for(
            "master_bp.admission_detail",
            adm_code=adm_code,
            password=password
        )
    )
# ================= DETAIL + PRINT =================


PARENT_PRINT = '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Admission Confirmation</title><style>@page{size:A4;margin:12mm}*{box-sizing:border-box}body{font:13px Arial;color:#18334d;background:#edf2f7;margin:0}.sheet{max-width:780px;margin:20px auto;background:white;padding:24px}header{text-align:center;border-bottom:2px solid #18334d;padding-bottom:10px}h1{font-size:23px;margin:0}h2{font-size:18px;margin:12px 0 4px}h3{font-size:13px;background:#e8eff7;padding:6px;margin:12px 0 6px}.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}.item{overflow-wrap:anywhere}.item small{display:block;color:#536579;margin-bottom:3px}.photo{float:right;width:90px;height:110px;object-fit:cover;margin-left:12px}table{width:100%;border-collapse:collapse}td,th{padding:5px;border-bottom:1px solid #ccd5df;text-align:left}td:last-child,th:last-child{text-align:right}.sign{display:flex;justify-content:space-between;margin-top:35px}.actions{margin:15px;text-align:center}button,a{padding:10px;color:#174c85}section{break-inside:avoid}@media print{body{background:white;font-size:11px}.sheet{margin:0;padding:0;max-width:none}.actions{display:none}h3{margin-top:8px}td,th{padding:3px}}</style></head><body><main class="sheet"><header><h1>{{school.school_name or school.name or \'School\'}}</h1><div>{{school.address or \'\'}}</div><div>{{school.phone or \'\'}} {{school.email or \'\'}}</div><h2>ADMISSION CONFIRMATION</h2><b>Academic Session: {{student.academic_session}} | PARENT COPY</b></header><section><h3>Student Details</h3>{% if student.photo %}<img class="photo" src="{{url_for(\'master_bp.student_photo\',adm_code=student.adm_code)}}" alt="Student photo">{% endif %}<div class="grid">{% for label,key in [(\'Admission No.\',\'adm_code\'),(\'Student Name\',\'student_name\'),(\'Admission Date\',\'doa\'),(\'Class\',\'class\'),(\'Section\',\'sec\'),(\'Date of Birth\',\'dob\'),(\'Gender\',\'gender\'),(\'Roll No.\',\'roll_no\'),(\'Bus No.\',\'bus_number\')] %}<div class="item"><small>{{label}}</small><b>{{student.get(key) or \'—\'}}</b></div>{% endfor %}</div></section><section><h3>Parent Details</h3><div class="grid">{% for label,key in [(\'Father Name\',\'father_name\'),(\'Mother Name\',\'mother_name\'),(\'Contact\',\'contact\'),(\'Address\',\'address\'),(\'Transport Stand\',\'transport_stand\')] %}<div class="item"><small>{{label}}</small>{{student.get(key) or \'—\'}}</div>{% endfor %}</div></section><section><h3>Annual Fee Structure (₹)</h3><table><tr><th>Fee Head</th><th>Annual Amount</th></tr>{% for h in student.fee_heads.values() %}<tr><td>{{h.name}}</td><td>{{\'%.2f\'|format(h.annual)}}</td></tr>{% endfor %}{% for label,key in [(\'Gross Fee\',\'gross_fee\'),(\'Discount\',\'discount\'),(\'Net Annual Fee\',\'total_fee\'),(\'Paid Fee\',\'paid_fee\'),(\'Balance Fee\',\'balance_fee\')] %}<tr><td><b>{{label}}</b></td><td>{{\'%.2f\'|format(student.get(key,0))}}</td></tr>{% endfor %}</table></section><section><h3>Parent Portal &amp; Mobile App Login</h3><div class="grid"><div><small>Username / Admission Code</small><br><b>{{student.adm_code}}</b></div><div><small>Initial Password</small><br><b>{{password or \'Contact school for password reset\'}}</b></div>{% if portal %}<div><small>Parent Portal</small><br>{{portal}}</div>{% endif %}</div><p>Keep credentials confidential. Contact school to change or reset your password.</p></section><small>This confirmation is not a fee payment receipt.</small><div class="sign"><span>Parent Signature</span><span>Admission In-charge</span><span>Principal Signature</span></div></main><div class="actions">{% if module_allowed(\'master_bp\',\'print\') %}<button onclick="window.print()">Print Admission Form</button>{% endif %}<a href="{{url_for(\'master_bp.index\')}}">New Admission</a></div></body></html>'

def parent_print(student, password=""):
    school = school_collection.find_one({"school_id":student["school_id"]}) or {}
    return render_template_string(PARENT_PRINT, student=student, school=school, password=password, portal=os.getenv("PARENT_PORTAL_URL", "")), 200, {"Cache-Control":"no-store", "Referrer-Policy":"no-referrer"}

@master_bp.route("/detail/<adm_code>")
def admission_detail(adm_code):
    db, scope = planned_scope("")
    student = db.student_sessions.find_one({**scope,"adm_code":adm_code.upper(),"status":"Active"})
    if not student: abort(404)
    return parent_print(student)

# ================= SCHOOL =================


def get_school():
    try:
        return school_collection.find_one({}, {"_id": 0}) or {}
    except:
        return {}


@master_bp.route("/photo/<adm_code>")
def student_photo(adm_code):
    if not session.get("user") or session.get("role") not in ("admin", "clerk"):
        abort(403)
    db, scope = planned_scope("")
    if not db.student_sessions.find_one({**scope,"adm_code":adm_code,"status":"Active"}): abort(404)
    return photo_response(photos, adm_code)

PLANNED_FORM = '\n<!DOCTYPE html>\n<html>\n<head>\n<title>New Admission</title>\n<meta name="viewport" content="width=device-width,initial-scale=1">\n<style>\n*{box-sizing:border-box}\nbody{font-family:Arial,sans-serif;background:linear-gradient(135deg,#eaf1fb,#f7f9fc);margin:0;padding:28px 16px;color:#243247}\n.box{max-width:1120px;margin:auto;background:#fff;padding:30px;border-radius:18px;box-shadow:0 12px 40px #17365d18;border:1px solid #e7edf5}\n.form-head{display:flex;align-items:center;gap:14px;padding-bottom:18px;margin-bottom:22px;border-bottom:1px solid #e8edf4}\n.head-icon{width:52px;height:52px;border-radius:15px;background:#eaf2ff;display:grid;place-items:center;font-size:27px}\nh2{color:#17365d;margin:0;font-size:25px}.sub{color:#718096;font-size:13px;margin:5px 0 0}\n.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:15px}\n.field label{display:block;font-weight:700;font-size:12px;color:#46566d;margin-bottom:7px;letter-spacing:.2px}\ninput,select{width:100%;padding:11px 12px;border:1px solid #d8e0eb;border-radius:9px;background:#fbfcfe;color:#26364b;font-size:14px;outline:none;transition:.2s}\ninput:focus,select:focus{border-color:#3977c9;background:#fff;box-shadow:0 0 0 3px #3977c91a}\n.full{grid-column:1/-1}\n.section-title{grid-column:1/-1;margin:17px 0 0;padding:11px 14px;background:#f0f5fc;border-left:4px solid #2d65a5;border-radius:8px;color:#17365d;font-weight:700;font-size:14px}\n.parent-wrap{grid-column:1/-1;display:grid;grid-template-columns:1fr 1fr;gap:15px}\n.parent-card{padding:17px;border:1px solid #e0e8f2;border-radius:13px;background:#fcfdff}\n.parent-card h3{margin:0 0 14px;color:#17365d;font-size:15px;display:flex;align-items:center;gap:8px}\n.parent-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}\n.parent-grid .field:first-child{grid-column:1/-1}\n.save-row{grid-column:1/-1;margin-top:12px}\nbutton{background:linear-gradient(135deg,#17365d,#2868a8);color:white;border:0;padding:13px 25px;border-radius:9px;cursor:pointer;font-weight:700;font-size:14px;box-shadow:0 5px 12px #17365d25}\nbutton:hover{filter:brightness(1.08);transform:translateY(-1px)}\n.photo-preview{display:none;width:100px;height:110px;object-fit:cover;margin-top:9px;border:1px solid #d5deea;border-radius:10px}\n@media(max-width:760px){body{padding:12px}.box{padding:18px}.grid{grid-template-columns:1fr 1fr}.parent-wrap{grid-template-columns:1fr}.section-title{grid-column:1/-1}}\n@media(max-width:480px){.grid,.parent-grid{grid-template-columns:1fr}.parent-grid .field:first-child{grid-column:auto}.full{grid-column:1/-1}.form-head{align-items:flex-start}.box{padding:15px}}\n</style>\n</head>\n<body>\n<div class="box">\n<div class="form-head"><div class="head-icon">🎓</div><div><h2>New Student Admission</h2><p class="sub">Academic Session: {{selected[:4]}}-{{selected[-2:]}}</p></div></div>\n<form method="post"\naction="{{ url_for(\'master_bp.save_planned\') }}"\nenctype="multipart/form-data">\n<input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="academic_session" value="{{selected}}"><div class="grid">\n<div class="section-title">👨\u200d🎓 Student Information</div>\n<!-- NAME -->\n<div class="field">\n<label>Student Name</label>\n<input name="student_name" required>\n</div>\n<!-- PHOTO AFTER NAME -->\n<div class="field">\n<label>Student Photo</label>\n<input type="file" id="photo" name="photo" accept="image/*">\n<img id="photoPreview" class="photo-preview">\n</div>\n<div class="field">\n<label>Class</label>\n<select id="class" name="class" required>\n<option value="">-- Select Class --</option>\n{% for c in fee_data %}\n<option value="{{ c }}">{{ c }}</option>\n{% endfor %}\n</select>\n</div>\n<div class="field">\n<label>Section</label>\n<select name="sec" required>\n<option value="">-- Select Section --</option>\n<option>A</option>\n<option>B</option>\n<option>C</option>\n</select>\n</div>\n<div class="field">\n<label>Category</label>\n<select name="catg">\n<option value="">-- Select Category --</option>\n<option>GEN</option>\n<option>OBC</option>\n<option>SC</option>\n<option>ST</option>\n</select>\n</div>\n<div class="field">\n<label>Gender</label>\n<select name="gender">\n<option value="">-- Select Gender --</option>\n<option>Male</option>\n<option>Female</option>\n<option>Other</option>\n</select>\n</div>\n<div class="field">\n<label>Date of Admission</label>\n<input type="date" name="doa">\n</div>\n<div class="field">\n<label>Contact</label>\n<input name="contact">\n</div>\n<div class="field">\n<label>Date of Birth</label>\n<input type="date" name="dob">\n</div>\n<div class="field">\n<label>Roll No.</label>\n<input name="roll_no">\n</div>\n<div class="field">\n<label>Student Aadhaar Number</label>\n<input name="aadhaar_no" inputmode="numeric" maxlength="12" pattern="[0-9]{12}" title="Enter 12 digit Aadhaar number">\n</div>\n<div class="field">\n<label>Religion</label>\n<select name="religion">\n<option value="">-- Select Religion --</option>\n<option>Hindu</option>\n<option>Sikh</option>\n<option>Muslim</option>\n<option>Christian</option>\n<option>Jain</option>\n<option>Other</option>\n</select>\n</div>\n<div class="field">\n<label>Bus Number</label>\n<input name="bus_number">\n</div>\n<div class="section-title">👪 Parent / Guardian Details</div>\n<div class="parent-wrap">\n<div class="parent-card">\n<h3>👨 Father Details</h3>\n<div class="parent-grid">\n<div class="field"><label>Father Name</label><input name="father_name"></div>\n<div class="field"><label>Occupation</label><input name="father_occupation"></div>\n<div class="field"><label>Aadhaar Number</label><input name="father_aadhaar" inputmode="numeric" maxlength="12" pattern="[0-9]{12}" title="Enter 12 digit Aadhaar number"></div>\n<div class="field"><label>Monthly Salary</label><input name="father_salary" type="number" min="0" step="0.01"></div>\n<div class="field"><label>Education</label><input name="father_education"></div>\n</div>\n</div>\n<div class="parent-card">\n<h3>👩 Mother Details</h3>\n<div class="parent-grid">\n<div class="field"><label>Mother Name</label><input name="mother_name"></div>\n<div class="field"><label>Occupation</label><input name="mother_occupation"></div>\n<div class="field"><label>Aadhaar Number</label><input name="mother_aadhaar" inputmode="numeric" maxlength="12" pattern="[0-9]{12}" title="Enter 12 digit Aadhaar number"></div>\n<div class="field"><label>Monthly Salary</label><input name="mother_salary" type="number" min="0" step="0.01"></div>\n<div class="field"><label>Education</label><input name="mother_education"></div>\n</div>\n</div>\n</div>\n<div class="section-title">👧 Sibling Details</div>\n<div class="field">\n<label>Sibling Name</label>\n<input name="sibling_name">\n</div>\n<div class="field">\n<label>Sibling Class</label>\n<input name="sibling_class">\n</div>\n<div class="section-title">📍 Address</div>\n<div class="field full">\n<label>Address</label>\n<input name="address">\n</div>\n<div class="section-title">Fee Structure</div>\n<div class="field"><label>Transport Stand</label><select name="transport_stand" id="stand"><option value="NIL">No Transport</option>{% for t in transports %}<option value="{{t.stand}}">{{t.stand}}</option>{% endfor %}</select></div>\n<div class="field"><label>Annual Discount (₹)</label><input type="number" name="discount" id="discount" min="0" step="0.01" value="0"></div>\n<div class="full"><table style="width:100%;text-align:left"><thead><tr><th>Fee Head</th><th>Amount</th><th>Units</th><th>Annual</th></tr></thead><tbody id="fees"></tbody></table><h3>Total: ₹ <span id="total">0.00</span></h3></div>\n<div class="save-row">{% if module_allowed(\'master_bp\',\'add\') %}<button>Save Admission</button>{% else %}<p>View only — saving is not permitted.</p>{% endif %}</div></div></form></div>\n<script>\nconst data={{fee_data|tojson}}, routes={{rates|tojson}}, transport={{transport_head|tojson}};\nfunction calc(){\n const rows=[...(data[document.getElementById(\'class\').value]||[])];\n if(transport) rows.push({...transport,amount:routes[document.getElementById(\'stand\').value]||0});\n let total=0;const body=document.getElementById(\'fees\');body.replaceChildren();\n for(const h of rows){const cents=Math.round(h.amount*100);const annual=h.percent.reduce((a,p)=>a+Math.round(cents*p/100),0)/100;total+=annual;\n const tr=body.insertRow();for(const v of [h.name,h.amount.toFixed(2),h.percent.reduce((a,p)=>a+p,0)/100,annual.toFixed(2)])tr.insertCell().textContent=v;}\n document.getElementById(\'total\').textContent=Math.max(0,total-(Number(document.getElementById(\'discount\').value)||0)).toFixed(2);\n}\ndocument.querySelectorAll(\'select,#discount\').forEach(x=>x.addEventListener(\'input\',calc));calc();\ndocument.getElementById(\'photo\').addEventListener(\'change\',function(){const p=document.getElementById(\'photoPreview\');if(this.files[0]){p.src=URL.createObjectURL(this.files[0]);p.style.display=\'block\';}});\n</script></body></html>'

# ================= UPCOMING SESSION ADMISSION =================
from datetime import timezone, timedelta
from dynamic_structure import money, annual
from academic_sessions import ensure_active_session
from pymongo.errors import PyMongoError

def planned_scope(selected):
    if not session.get("user") or session.get("role") not in ("admin", "clerk"):
        abort(403)
    sid = session.get("school_id") or "SCHOOL001"
    db = master_collection.database
    active = ensure_active_session(db, sid)
    if not active or active.get("start_year",0)<2027 or (selected and selected != active["session_name"]):
        raise ValueError("Admission is allowed only in the active academic session.")
    selected = active["session_name"]
    return db, {"school_id":sid,"academic_session":selected}

def planned_config(db, scope):
    heads = list(db.fee_heads.find({**scope,"active":True}))
    required = {h["code"] for h in heads if h["code"]!="transport_fee"}
    structures = {r["class_name"]:r["amounts"] for r in db.fee_structures.find(scope) if heads and r.get("amounts") and required.issubset(r["amounts"])}
    transport = next((h for h in heads if h["code"]=="transport_fee"),None)
    routes = list(db.transport_fee_structures.find({**scope,"active":True})) if transport else []
    return heads, structures, transport, routes

@master_bp.route("/planned", methods=["GET"])
def planned_admission():
    try:
        selected=request.args.get("academic_session", "")
        db, scope=planned_scope(selected)
        selected=scope["academic_session"]
        heads, structures, transport, routes=planned_config(db,scope)
        if not structures:
            return "Save complete class fee structures for " + selected + " in Management > Fee Structure first.",400
        def row(h,amount):
            return {"name":h["name"],"amount":money(amount),"percent":list(h["month_percent"].values())}
        data={c:[row(h,a[h["code"]]) for h in heads if h["code"]!="transport_fee"] for c,a in structures.items()}
        return render_template_string(PLANNED_FORM,selected=selected,csrf=session.setdefault("planned_admission_csrf",secrets.token_urlsafe(32)),fee_data=data,transports=routes,rates={r["stand"]:money(r["charges"]) for r in routes},transport_head=row(transport,0) if transport else None)
    except ValueError as e:
        return str(e),400

@master_bp.route("/planned/save",methods=["POST"])
def save_planned():
    try:
        selected=request.form.get("academic_session","")
        db,scope=planned_scope(selected)
        selected=scope["academic_session"]
        if not secrets.compare_digest(session.get("planned_admission_csrf","!"),request.form.get("csrf","")):
            abort(403)
        heads,structures,transport,routes=planned_config(db,scope)
        cls=request.form.get("class","")
        sec=request.form.get("sec","")
        name=request.form.get("student_name","").strip()
        stand=request.form.get("transport_stand","NIL")
        if cls not in structures or sec not in ("A","B","C","D","E") or not name:
            raise ValueError("Enter student name, valid class and section.")
        rate=0
        if stand!="NIL":
            route=next((r for r in routes if r["stand"]==stand),None)
            if not route:
                raise ValueError("Invalid transport stand.")
            rate=money(route["charges"])
        fees={}
        for h in heads:
            k=h["code"]
            amount=rate if k=="transport_fee" else money(structures[cls][k])
            fees[k]={"name":h["name"],"amount":amount,"month_percent":h["month_percent"],"annual":annual(amount,h["month_percent"])}
        gross=money(sum(h["annual"] for h in fees.values()))
        discount=money(request.form.get("discount","0"))
        if discount>gross:
            raise ValueError("Discount exceeds total fee.")
        total=money(gross-discount)
        fields="student_name catg gender father_name mother_name address contact doa dob roll_no aadhaar_no religion bus_number father_occupation father_aadhaar father_education mother_occupation mother_aadhaar mother_education sibling_name sibling_class".split()
        profile={k:request.form.get(k,"").strip() for k in fields}
        for k in ("father_salary","mother_salary"):
            profile[k]=money(request.form.get(k) or 0)
        now = datetime.now(timezone.utc)
        local_now = now.astimezone(timezone(timedelta(hours=5, minutes=30)))
        if not profile["doa"]: profile["doa"] = local_now.date().isoformat()
        if profile["doa"]:
            profile["doa"]=datetime.strptime(profile["doa"],"%Y-%m-%d").strftime("%d-%m-%Y")
        col=db.student_sessions
        col.create_index([("school_id",1),("academic_session",1),("adm_code",1)],unique=True)
        while True:
            r=counters_collection.find_one_and_update({"_id":"adm_code"},{"$inc":{"seq":1}},upsert=True,return_document=ReturnDocument.AFTER)
            adm=f"ADM-{r['seq']:04d}"
            if not master_collection.find_one({"adm_code":adm}) and not col.find_one({"adm_code":adm}):
                break
        password=str(100000 + secrets.randbelow(900000))
        photo=request.files.get("photo")
        photo_path=save_photo(photos,photo,adm) if photo and photo.filename else None
        doc={**profile,**scope,"adm_code":adm,"class":cls,"sec":sec,"fee_heads":fees,"transport_stand":stand,"transport_charges":rate,"discount":discount,"gross_fee":gross,"total_fee":total,"previous_pending_fee":0,"paid_fee":0,"balance_fee":total,"status":"Active","admission_type":"New","photo":photo_path,"password_hash":generate_password_hash(password),"created_at":now,"created_at_ist":local_now.isoformat(timespec="seconds"),"created_by":session["user"]}
        col.insert_one(doc)
        return parent_print(doc, password)
    except (ValueError,KeyError,TypeError) as e:
        return str(e),400
    except PyMongoError:
        return "Database save failed. Check planned records before retrying.",503

app.register_blueprint(master_bp)
