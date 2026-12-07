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
FORM_HTML = """
<!DOCTYPE html>
<html>
<head>
<title>New Admission</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{box-sizing:border-box}
body{font-family:Arial,sans-serif;background:linear-gradient(135deg,#eaf1fb,#f7f9fc);margin:0;padding:28px 16px;color:#243247}
.box{max-width:1120px;margin:auto;background:#fff;padding:30px;border-radius:18px;box-shadow:0 12px 40px #17365d18;border:1px solid #e7edf5}
.form-head{display:flex;align-items:center;gap:14px;padding-bottom:18px;margin-bottom:22px;border-bottom:1px solid #e8edf4}
.head-icon{width:52px;height:52px;border-radius:15px;background:#eaf2ff;display:grid;place-items:center;font-size:27px}
h2{color:#17365d;margin:0;font-size:25px}.sub{color:#718096;font-size:13px;margin:5px 0 0}
.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:15px}
.field label{display:block;font-weight:700;font-size:12px;color:#46566d;margin-bottom:7px;letter-spacing:.2px}
input,select{width:100%;padding:11px 12px;border:1px solid #d8e0eb;border-radius:9px;background:#fbfcfe;color:#26364b;font-size:14px;outline:none;transition:.2s}
input:focus,select:focus{border-color:#3977c9;background:#fff;box-shadow:0 0 0 3px #3977c91a}
.full{grid-column:1/-1}
.section-title{grid-column:1/-1;margin:17px 0 0;padding:11px 14px;background:#f0f5fc;border-left:4px solid #2d65a5;border-radius:8px;color:#17365d;font-weight:700;font-size:14px}
.parent-wrap{grid-column:1/-1;display:grid;grid-template-columns:1fr 1fr;gap:15px}
.parent-card{padding:17px;border:1px solid #e0e8f2;border-radius:13px;background:#fcfdff}
.parent-card h3{margin:0 0 14px;color:#17365d;font-size:15px;display:flex;align-items:center;gap:8px}
.parent-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.parent-grid .field:first-child{grid-column:1/-1}
.save-row{grid-column:1/-1;margin-top:12px}
button{background:linear-gradient(135deg,#17365d,#2868a8);color:white;border:0;padding:13px 25px;border-radius:9px;cursor:pointer;font-weight:700;font-size:14px;box-shadow:0 5px 12px #17365d25}
button:hover{filter:brightness(1.08);transform:translateY(-1px)}
.photo-preview{display:none;width:100px;height:110px;object-fit:cover;margin-top:9px;border:1px solid #d5deea;border-radius:10px}
@media(max-width:760px){body{padding:12px}.box{padding:18px}.grid{grid-template-columns:1fr 1fr}.parent-wrap{grid-template-columns:1fr}.section-title{grid-column:1/-1}}
@media(max-width:480px){.grid,.parent-grid{grid-template-columns:1fr}.parent-grid .field:first-child{grid-column:auto}.full{grid-column:1/-1}.form-head{align-items:flex-start}.box{padding:15px}}
</style>
</head>
<body>
<div class="box">
<div class="form-head"><div class="head-icon">🎓</div><div><h2>New Student Admission</h2><p class="sub">Enter student, parent and fee information</p></div></div>
{% if upcoming %}<p>Upcoming session: {% for a in upcoming %}<a href="{{url_for('master_bp.planned_admission',academic_session=a.session_name)}}">{{a.session_name}} New Admission</a> &nbsp; {% endfor %}</p>{% endif %}
<form method="post"
action="{{ url_for('master_bp.save_master') }}"
enctype="multipart/form-data">
<div class="grid">
<div class="section-title">👨‍🎓 Student Information</div>
<!-- NAME -->
<div class="field">
<label>Student Name</label>
<input name="student_name" required>
</div>
<!-- PHOTO AFTER NAME -->
<div class="field">
<label>Student Photo</label>
<input type="file" id="photo" name="photo" accept="image/*">
<img id="photoPreview" class="photo-preview">
</div>
<div class="field">
<label>Class</label>
<select id="class" name="class" required>
<option value="">-- Select Class --</option>
{% for c in fee_data %}
<option value="{{ c }}">{{ c }}</option>
{% endfor %}
</select>
</div>
<div class="field">
<label>Section</label>
<select name="sec" required>
<option value="">-- Select Section --</option>
<option>A</option>
<option>B</option>
<option>C</option>
</select>
</div>
<div class="field">
<label>Category</label>
<select name="catg">
<option value="">-- Select Category --</option>
<option>GEN</option>
<option>OBC</option>
<option>SC</option>
<option>ST</option>
</select>
</div>
<div class="field">
<label>Gender</label>
<select name="gender">
<option value="">-- Select Gender --</option>
<option>Male</option>
<option>Female</option>
<option>Other</option>
</select>
</div>
<div class="field">
<label>Date of Admission</label>
<input type="date" name="doa">
</div>
<div class="field">
<label>Contact</label>
<input name="contact">
</div>
<div class="field">
<label>Date of Birth</label>
<input type="date" name="dob">
</div>
<div class="field">
<label>Roll No.</label>
<input name="roll_no">
</div>
<div class="field">
<label>Student Aadhaar Number</label>
<input name="aadhaar_no" inputmode="numeric" maxlength="12" pattern="[0-9]{12}" title="Enter 12 digit Aadhaar number">
</div>
<div class="field">
<label>Religion</label>
<select name="religion">
<option value="">-- Select Religion --</option>
<option>Hindu</option>
<option>Sikh</option>
<option>Muslim</option>
<option>Christian</option>
<option>Jain</option>
<option>Other</option>
</select>
</div>
<div class="field">
<label>Bus Number</label>
<input name="bus_number">
</div>
<div class="section-title">👪 Parent / Guardian Details</div>
<div class="parent-wrap">
<div class="parent-card">
<h3>👨 Father Details</h3>
<div class="parent-grid">
<div class="field"><label>Father Name</label><input name="father_name"></div>
<div class="field"><label>Occupation</label><input name="father_occupation"></div>
<div class="field"><label>Aadhaar Number</label><input name="father_aadhaar" inputmode="numeric" maxlength="12" pattern="[0-9]{12}" title="Enter 12 digit Aadhaar number"></div>
<div class="field"><label>Monthly Salary</label><input name="father_salary" type="number" min="0" step="0.01"></div>
<div class="field"><label>Education</label><input name="father_education"></div>
</div>
</div>
<div class="parent-card">
<h3>👩 Mother Details</h3>
<div class="parent-grid">
<div class="field"><label>Mother Name</label><input name="mother_name"></div>
<div class="field"><label>Occupation</label><input name="mother_occupation"></div>
<div class="field"><label>Aadhaar Number</label><input name="mother_aadhaar" inputmode="numeric" maxlength="12" pattern="[0-9]{12}" title="Enter 12 digit Aadhaar number"></div>
<div class="field"><label>Monthly Salary</label><input name="mother_salary" type="number" min="0" step="0.01"></div>
<div class="field"><label>Education</label><input name="mother_education"></div>
</div>
</div>
</div>
<div class="section-title">👧 Sibling Details</div>
<div class="field">
<label>Sibling Name</label>
<input name="sibling_name">
</div>
<div class="field">
<label>Sibling Class</label>
<input name="sibling_class">
</div>
<div class="section-title">📍 Address</div>
<div class="field full">
<label>Address</label>
<input name="address">
</div>
<div class="section-title">💰 Fee Structure</div>
<div class="field">
<label>Admission Fee</label>
<input id="admission_fee" name="admission_fee" type="number" value="0">
</div>
<div class="field">
<label>Annual Fee</label>
<input id="annual_fee" name="annual_fee" type="number" value="0">
</div>
<div class="field">
<label>Development Fee</label>
<input id="devl_fee" name="devl_fee" type="number" value="0">
</div>
<div class="field">
<label>Monthly Tuition Fee</label>
<input id="tuition_fee" name="tuition_fee" type="number" value="0">
</div>
<div class="field">
<label>Discount (On Tuition)</label>
<input id="discount" name="discount" type="number" value="0">
</div>
<div class="field">
<label>Transport Stand</label>
<select id="stand" name="transport_stand">
<option value="NIL">-- No Transport --</option>
{% for t in transports %}
<option value="{{ t.stand }}" data-charge="{{ t.charges }}">
{{ t.stand }} - ₹{{ t.charges }}
</option>
{% endfor %}
</select>
</div>
<div class="field">
<label>Transport Charges</label>
<input id="transport_charges" name="transport_charges" type="number" value="0">
</div>
<div class="field">
<label>E-Class Monthly</label>
<input name="eclass" type="number" value="0">
</div>
<div class="field">
<label>Science Monthly</label>
<input name="science" type="number" value="0">
</div>
<div class="field">
<label>Computer Monthly</label>
<input name="computer" type="number" value="0">
</div>
<div class="field">
<label>KGarten Monthly</label>
<input name="kgarten" type="number" value="0">
</div>
<div class="field">
<label>Fee Total</label>
<input id="total_fee" readonly>
</div>
<div class="save-row">
<button type="submit">💾 Save Admission</button>
</div>
</div>
</form>
</div>
<script>
const feeData={{ fee_data|tojson }};
const cls=document.getElementById("class");
const discount=document.getElementById("discount");
const stand=document.getElementById("stand");
const photo=document.getElementById("photo");
const preview=document.getElementById("photoPreview");
function tuition(){
    let f=feeData[cls.value];
    if(!f)return;
    let t=Number(f.tuition)||0;
    let d=Number(discount.value)||0;
    document.getElementById("tuition_fee").value=Math.max(t-d,0);
    total();
}
function total(){
    let a=+document.getElementById("admission_fee").value||0;
    let y=+document.getElementById("annual_fee").value||0;
    let d=+document.getElementById("devl_fee").value||0;
    let t=+document.getElementById("tuition_fee").value||0;
    let tr=+document.getElementById("transport_charges").value||0;
    let ec=+document.querySelector('[name="eclass"]').value||0;
    let sc=+document.querySelector('[name="science"]').value||0;
    let co=+document.querySelector('[name="computer"]').value||0;
    let kg=+document.querySelector('[name="kgarten"]').value||0;
    document.getElementById("total_fee").value=
        a+y+d*12+t*12+tr*10.5+ec*12+sc*12+co*12+kg*12;
}
cls.addEventListener("change",()=>{
    let f=feeData[cls.value];
    if(!f)return;
    document.getElementById("admission_fee").value=f.admission||0;
    document.getElementById("annual_fee").value=f.annual||0;
    document.getElementById("devl_fee").value=f.development||0;
    tuition();
});
discount.addEventListener("input",tuition);
stand.addEventListener("change",function(){
    document.getElementById("transport_charges").value=
        this.options[this.selectedIndex].dataset.charge||0;
    total();
});
document.querySelectorAll('input[type="number"]').forEach(x=>{
    x.addEventListener("input",total);
});
/* PHOTO PREVIEW */
photo.addEventListener("change",function(){
    let file=this.files[0];
    if(!file){
        preview.src="";
        preview.style.display="none";
        return;
    }
    if(!file.type.startsWith("image/")){
        alert("Please select an image file.");
        this.value="";
        preview.src="";
        preview.style.display="none";
        return;
    }
    let reader=new FileReader();
    reader.onload=e=>{
        preview.src=e.target.result;
        preview.style.display="block";
    };
    reader.readAsDataURL(file);
});
total();
</script>
</body>
</html>
"""
# ================= FORM =================


@master_bp.route("/", methods=["GET"])
def index():
    fee_data = load_fee_data()
    transports = list(
        transport_collection.find(
            {},
            {"_id": 0, "stand": 1, "charges": 1}
        )
    )
    return render_template_string(
        FORM_HTML,
        fee_data=fee_data,
        upcoming=list(master_collection.database.academic_sessions.find({"school_id":session.get("school_id") or "SCHOOL001","status":"Upcoming"})) if session.get("role")=="admin" else [],
        transports=transports
    )
# ================= SAVE =================


@master_bp.route("/save", methods=["POST"])
def save_master():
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


@master_bp.route("/detail/<adm_code>")
def admission_detail(adm_code):
    student = master_collection.find_one(
        {"adm_code": adm_code}
    )
    if not student:
        return "Student not found", 404
    school = get_school()
    password = request.args.get("password", "")
    photo_url = None
    if str(student.get("photo") or "").startswith("mongodb:"):
        photo_url = url_for("master_bp.student_photo", adm_code=adm_code)
    elif student.get("photo"):
        photo_url = url_for(
            "static",
            filename=student["photo"]
        )
    return render_template_string(
        """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Student Registration - {{ school.get("school_name","School") }}</title>
<style>
*{box-sizing:border-box}
@page{size:A4;margin:9mm}
body{font-family:Arial,sans-serif;background:#eef2f7;color:#243247;margin:0;padding:16px;font-size:12px}
.sheet{max-width:900px;margin:auto;background:#fff;padding:18px;border:1px solid #dce4ef;border-radius:12px;box-shadow:0 5px 22px #1b355015}
.school-head{text-align:center;border-bottom:2px solid #234b78;padding:0 0 10px;margin-bottom:12px}
.school-head h1{font-size:22px;color:#173d68;margin:0 0 4px;text-transform:uppercase}
.school-head p{margin:2px;color:#58677a;font-size:11px}
.doc-title{display:inline-block;background:#eaf2fb;color:#173d68;border:1px solid #cbdcf0;border-radius:20px;padding:5px 16px;margin-top:7px;font-weight:bold;letter-spacing:.7px}
.student-head{display:flex;gap:12px;align-items:flex-start}
.student-grid{flex:1;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px}
.item{background:#f7f9fc;border:1px solid #e4eaf2;border-radius:5px;padding:6px 8px;min-height:39px;overflow-wrap:anywhere}
.item b{display:block;color:#53657a;font-size:9px;text-transform:uppercase;margin-bottom:3px;letter-spacing:.3px}
.item span{font-size:11px;font-weight:600;color:#1e2e42}
.photo{width:92px;height:108px;object-fit:cover;border:1px solid #cbd5e1;border-radius:6px;padding:3px}
.section{margin-top:11px}
.section-title{font-size:12px;font-weight:bold;color:#173d68;border-bottom:1px solid #d7e1ed;padding:0 0 5px;margin:0 0 7px;text-transform:uppercase;letter-spacing:.5px}
.parent-wrap{display:grid;grid-template-columns:1fr 1fr;gap:9px}
.parent-card{border:1px solid #dce5ef;border-radius:7px;padding:8px;background:#fbfcfe}
.parent-card h3{font-size:11px;margin:0 0 7px;color:#173d68}
.parent-grid{display:grid;grid-template-columns:1fr 1fr;gap:5px}
.sibling-grid{display:grid;grid-template-columns:1fr 1fr;gap:6px}
.address{margin-top:7px}
.login{margin-top:10px;background:#eff6ff;border:1px solid #c9dcf4;border-radius:7px;padding:9px}
.login h3{font-size:11px;color:#173d68;margin:0 0 6px}
.login-grid{display:grid;grid-template-columns:1fr 1fr;gap:6px}
.fee{margin-top:10px}
.fee-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:5px}
.total{margin-top:7px;background:#173d68;color:#fff;border-radius:6px;padding:8px 10px;font-weight:bold;display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap}
.actions{text-align:center;margin:14px auto}
button{background:#173d68;color:#fff;border:0;padding:10px 20px;border-radius:6px;margin:4px;cursor:pointer;font-weight:bold}
@media(max-width:650px){body{padding:7px}.sheet{padding:10px}.student-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.parent-wrap{grid-template-columns:1fr}.fee-grid{grid-template-columns:repeat(2,1fr)}.photo{width:76px;height:92px}}
@media print{
 body{background:#fff;padding:0;font-size:10px}
 .sheet{max-width:none;border:0;border-radius:0;box-shadow:none;padding:0}
 .school-head{padding-bottom:6px;margin-bottom:7px}
 .school-head h1{font-size:18px}
 .doc-title{padding:3px 12px;margin-top:4px}
 .item{padding:4px 6px;min-height:32px}
 .section{margin-top:7px}
 .section-title{margin-bottom:5px;padding-bottom:3px}
 .parent-card{padding:6px}
 .login{margin-top:7px;padding:6px}
 .fee{margin-top:7px}
 .total{margin-top:5px;padding:6px}
 .actions{display:none}
}
</style>
</head>
<body>
<div class="sheet">
 <header class="school-head">
  <h1>{{ school.get("school_name","MODERN ERA SCHOOL") }}</h1>
  <p>{{ school.get("address","") }}</p>
  <p>{{ school.get("phone","") }}</p>
  <div class="doc-title">STUDENT REGISTRATION FORM</div>
 </header>

 <section>
  <div class="section-title">Student Details</div>
  <div class="student-head">
   <div class="student-grid">
    <div class="item"><b>Admission Code</b><span>{{ student.get("adm_code","") }}</span></div>
    <div class="item"><b>Student Name</b><span>{{ student.get("student_name","") }}</span></div>
    <div class="item"><b>Class / Section</b><span>{{ student.get("class","") }} / {{ student.get("sec","") }}</span></div>
    <div class="item"><b>Roll Number</b><span>{{ student.get("roll_no","") }}</span></div>
    <div class="item"><b>Date of Birth</b><span>{{ student.get("dob","") }}</span></div>
    <div class="item"><b>Date of Admission</b><span>{{ student.get("doa","") }}</span></div>
    <div class="item"><b>Gender</b><span>{{ student.get("gender","") }}</span></div>
    <div class="item"><b>Category</b><span>{{ student.get("catg","") }}</span></div>
    <div class="item"><b>Religion</b><span>{{ student.get("religion","") }}</span></div>
    <div class="item"><b>Student Aadhaar</b><span>{{ student.get("aadhaar_no","") }}</span></div>
    <div class="item"><b>Contact Number</b><span>{{ student.get("contact","") }}</span></div>
    <div class="item"><b>Bus Number</b><span>{{ student.get("bus_number","") }}</span></div>
   </div>
   {% if photo_url %}<img src="{{ photo_url }}" class="photo">{% endif %}
  </div>
  <div class="item address"><b>Address</b><span>{{ student.get("address","") }}</span></div>
 </section>

 <section class="section">
  <div class="section-title">Parent / Guardian Details</div>
  <div class="parent-wrap">
   <div class="parent-card">
    <h3>FATHER DETAILS</h3>
    <div class="parent-grid">
     <div class="item"><b>Father Name</b><span>{{ student.get("father_name","") }}</span></div>
     <div class="item"><b>Occupation</b><span>{{ student.get("father_occupation","") }}</span></div>
     <div class="item"><b>Aadhaar Number</b><span>{{ student.get("father_aadhaar","") }}</span></div>
     <div class="item"><b>Monthly Salary</b><span>₹{{ student.get("father_salary",0) }}</span></div>
     <div class="item" style="grid-column:1/-1"><b>Education</b><span>{{ student.get("father_education","") }}</span></div>
    </div>
   </div>
   <div class="parent-card">
    <h3>MOTHER DETAILS</h3>
    <div class="parent-grid">
     <div class="item"><b>Mother Name</b><span>{{ student.get("mother_name","") }}</span></div>
     <div class="item"><b>Occupation</b><span>{{ student.get("mother_occupation","") }}</span></div>
     <div class="item"><b>Aadhaar Number</b><span>{{ student.get("mother_aadhaar","") }}</span></div>
     <div class="item"><b>Monthly Salary</b><span>₹{{ student.get("mother_salary",0) }}</span></div>
     <div class="item" style="grid-column:1/-1"><b>Education</b><span>{{ student.get("mother_education","") }}</span></div>
    </div>
   </div>
  </div>
 </section>

 <section class="section">
  <div class="section-title">Sibling Details</div>
  <div class="sibling-grid">
   <div class="item"><b>Sibling Name</b><span>{{ student.get("sibling_name","") }}</span></div>
   <div class="item"><b>Sibling Class</b><span>{{ student.get("sibling_class","") }}</span></div>
  </div>
 </section>

 <section class="login">
  <h3>PARENT ONLINE FEE LOGIN</h3>
  <div class="login-grid">
   <div class="item"><b>Login ID / Admission Code</b><span>{{ student.get("adm_code","") }}</span></div>
   <div class="item"><b>Parent Password</b><span>{{ password if password else "Password already saved securely." }}</span></div>
  </div>
 </section>

 <section class="fee">
  <div class="section-title">Fee Details</div>
  <div class="fee-grid">
   <div class="item"><b>Admission Fee</b><span>₹{{ student.get("admission_fee",0) }}</span></div>
   <div class="item"><b>Annual Fee</b><span>₹{{ student.get("annual_fee",0) }}</span></div>
   <div class="item"><b>Development Fee</b><span>₹{{ student.get("devl_fee",0) }}</span></div>
   <div class="item"><b>Tuition Total</b><span>₹{{ student.get("tuition_total",0) }}</span></div>
   <div class="item"><b>Transport Total</b><span>₹{{ student.get("transport_total",0) }}</span></div>
   <div class="item"><b>E-Class</b><span>₹{{ student.get("eclass",0) }}</span></div>
   <div class="item"><b>Science</b><span>₹{{ student.get("science",0) }}</span></div>
   <div class="item"><b>Computer</b><span>₹{{ student.get("computer",0) }}</span></div>
   <div class="item"><b>KGarten</b><span>₹{{ student.get("kgarten",0) }}</span></div>
  </div>
  <div class="total">
   <span>Total Fee: ₹{{ student.get("total_fee",0) }}</span>
   <span>Paid: ₹{{ student.get("paid_fee",0) }}</span>
   <span>Balance: ₹{{ student.get("balance_fee",0) }}</span>
  </div>
 </section>
</div>
<div class="actions">
 <button onclick="window.print()">🖨️ Print Registration Form</button>
 <button onclick="location.href='{{ url_for("master_bp.index") }}'">＋ New Admission</button>
</div>
</body>
</html>
""",
        student=student,
        school=school,
        photo_url=photo_url,
        password=password
    )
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
    return photo_response(photos, adm_code)

PLANNED_FORM = '\n<!DOCTYPE html>\n<html>\n<head>\n<title>New Admission</title>\n<meta name="viewport" content="width=device-width,initial-scale=1">\n<style>\n*{box-sizing:border-box}\nbody{font-family:Arial,sans-serif;background:linear-gradient(135deg,#eaf1fb,#f7f9fc);margin:0;padding:28px 16px;color:#243247}\n.box{max-width:1120px;margin:auto;background:#fff;padding:30px;border-radius:18px;box-shadow:0 12px 40px #17365d18;border:1px solid #e7edf5}\n.form-head{display:flex;align-items:center;gap:14px;padding-bottom:18px;margin-bottom:22px;border-bottom:1px solid #e8edf4}\n.head-icon{width:52px;height:52px;border-radius:15px;background:#eaf2ff;display:grid;place-items:center;font-size:27px}\nh2{color:#17365d;margin:0;font-size:25px}.sub{color:#718096;font-size:13px;margin:5px 0 0}\n.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:15px}\n.field label{display:block;font-weight:700;font-size:12px;color:#46566d;margin-bottom:7px;letter-spacing:.2px}\ninput,select{width:100%;padding:11px 12px;border:1px solid #d8e0eb;border-radius:9px;background:#fbfcfe;color:#26364b;font-size:14px;outline:none;transition:.2s}\ninput:focus,select:focus{border-color:#3977c9;background:#fff;box-shadow:0 0 0 3px #3977c91a}\n.full{grid-column:1/-1}\n.section-title{grid-column:1/-1;margin:17px 0 0;padding:11px 14px;background:#f0f5fc;border-left:4px solid #2d65a5;border-radius:8px;color:#17365d;font-weight:700;font-size:14px}\n.parent-wrap{grid-column:1/-1;display:grid;grid-template-columns:1fr 1fr;gap:15px}\n.parent-card{padding:17px;border:1px solid #e0e8f2;border-radius:13px;background:#fcfdff}\n.parent-card h3{margin:0 0 14px;color:#17365d;font-size:15px;display:flex;align-items:center;gap:8px}\n.parent-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}\n.parent-grid .field:first-child{grid-column:1/-1}\n.save-row{grid-column:1/-1;margin-top:12px}\nbutton{background:linear-gradient(135deg,#17365d,#2868a8);color:white;border:0;padding:13px 25px;border-radius:9px;cursor:pointer;font-weight:700;font-size:14px;box-shadow:0 5px 12px #17365d25}\nbutton:hover{filter:brightness(1.08);transform:translateY(-1px)}\n.photo-preview{display:none;width:100px;height:110px;object-fit:cover;margin-top:9px;border:1px solid #d5deea;border-radius:10px}\n@media(max-width:760px){body{padding:12px}.box{padding:18px}.grid{grid-template-columns:1fr 1fr}.parent-wrap{grid-template-columns:1fr}.section-title{grid-column:1/-1}}\n@media(max-width:480px){.grid,.parent-grid{grid-template-columns:1fr}.parent-grid .field:first-child{grid-column:auto}.full{grid-column:1/-1}.form-head{align-items:flex-start}.box{padding:15px}}\n</style>\n</head>\n<body>\n<div class="box">\n<div class="form-head"><div class="head-icon">🎓</div><div><h2>New Student Admission</h2><p class="sub">Upcoming session {{selected}} — planning only</p></div></div>\n<form method="post"\naction="{{ url_for(\'master_bp.save_planned\') }}"\nenctype="multipart/form-data">\n<input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="academic_session" value="{{selected}}"><div class="grid">\n<div class="section-title">👨\u200d🎓 Student Information</div>\n<!-- NAME -->\n<div class="field">\n<label>Student Name</label>\n<input name="student_name" required>\n</div>\n<!-- PHOTO AFTER NAME -->\n<div class="field">\n<label>Student Photo</label>\n<input type="file" id="photo" name="photo" accept="image/*">\n<img id="photoPreview" class="photo-preview">\n</div>\n<div class="field">\n<label>Class</label>\n<select id="class" name="class" required>\n<option value="">-- Select Class --</option>\n{% for c in fee_data %}\n<option value="{{ c }}">{{ c }}</option>\n{% endfor %}\n</select>\n</div>\n<div class="field">\n<label>Section</label>\n<select name="sec" required>\n<option value="">-- Select Section --</option>\n<option>A</option>\n<option>B</option>\n<option>C</option>\n</select>\n</div>\n<div class="field">\n<label>Category</label>\n<select name="catg">\n<option value="">-- Select Category --</option>\n<option>GEN</option>\n<option>OBC</option>\n<option>SC</option>\n<option>ST</option>\n</select>\n</div>\n<div class="field">\n<label>Gender</label>\n<select name="gender">\n<option value="">-- Select Gender --</option>\n<option>Male</option>\n<option>Female</option>\n<option>Other</option>\n</select>\n</div>\n<div class="field">\n<label>Date of Admission</label>\n<input type="date" name="doa">\n</div>\n<div class="field">\n<label>Contact</label>\n<input name="contact">\n</div>\n<div class="field">\n<label>Date of Birth</label>\n<input type="date" name="dob">\n</div>\n<div class="field">\n<label>Roll No.</label>\n<input name="roll_no">\n</div>\n<div class="field">\n<label>Student Aadhaar Number</label>\n<input name="aadhaar_no" inputmode="numeric" maxlength="12" pattern="[0-9]{12}" title="Enter 12 digit Aadhaar number">\n</div>\n<div class="field">\n<label>Religion</label>\n<select name="religion">\n<option value="">-- Select Religion --</option>\n<option>Hindu</option>\n<option>Sikh</option>\n<option>Muslim</option>\n<option>Christian</option>\n<option>Jain</option>\n<option>Other</option>\n</select>\n</div>\n<div class="field">\n<label>Bus Number</label>\n<input name="bus_number">\n</div>\n<div class="section-title">👪 Parent / Guardian Details</div>\n<div class="parent-wrap">\n<div class="parent-card">\n<h3>👨 Father Details</h3>\n<div class="parent-grid">\n<div class="field"><label>Father Name</label><input name="father_name"></div>\n<div class="field"><label>Occupation</label><input name="father_occupation"></div>\n<div class="field"><label>Aadhaar Number</label><input name="father_aadhaar" inputmode="numeric" maxlength="12" pattern="[0-9]{12}" title="Enter 12 digit Aadhaar number"></div>\n<div class="field"><label>Monthly Salary</label><input name="father_salary" type="number" min="0" step="0.01"></div>\n<div class="field"><label>Education</label><input name="father_education"></div>\n</div>\n</div>\n<div class="parent-card">\n<h3>👩 Mother Details</h3>\n<div class="parent-grid">\n<div class="field"><label>Mother Name</label><input name="mother_name"></div>\n<div class="field"><label>Occupation</label><input name="mother_occupation"></div>\n<div class="field"><label>Aadhaar Number</label><input name="mother_aadhaar" inputmode="numeric" maxlength="12" pattern="[0-9]{12}" title="Enter 12 digit Aadhaar number"></div>\n<div class="field"><label>Monthly Salary</label><input name="mother_salary" type="number" min="0" step="0.01"></div>\n<div class="field"><label>Education</label><input name="mother_education"></div>\n</div>\n</div>\n</div>\n<div class="section-title">👧 Sibling Details</div>\n<div class="field">\n<label>Sibling Name</label>\n<input name="sibling_name">\n</div>\n<div class="field">\n<label>Sibling Class</label>\n<input name="sibling_class">\n</div>\n<div class="section-title">📍 Address</div>\n<div class="field full">\n<label>Address</label>\n<input name="address">\n</div>\n<div class="section-title">Fee Structure</div>\n<div class="field"><label>Transport Stand</label><select name="transport_stand" id="stand"><option value="NIL">No Transport</option>{% for t in transports %}<option value="{{t.stand}}">{{t.stand}}</option>{% endfor %}</select></div>\n<div class="field"><label>Annual Discount (₹)</label><input type="number" name="discount" id="discount" min="0" step="0.01" value="0"></div>\n<div class="full"><table style="width:100%;text-align:left"><thead><tr><th>Fee Head</th><th>Amount</th><th>Units</th><th>Annual</th></tr></thead><tbody id="fees"></tbody></table><h3>Total: ₹ <span id="total">0.00</span></h3></div>\n<div class="save-row"><button>Save Planned Admission</button></div></div></form></div>\n<script>\nconst data={{fee_data|tojson}}, routes={{rates|tojson}}, transport={{transport_head|tojson}};\nfunction calc(){\n const rows=[...(data[document.getElementById(\'class\').value]||[])];\n if(transport) rows.push({...transport,amount:routes[document.getElementById(\'stand\').value]||0});\n let total=0;const body=document.getElementById(\'fees\');body.replaceChildren();\n for(const h of rows){const cents=Math.round(h.amount*100);const annual=h.percent.reduce((a,p)=>a+Math.round(cents*p/100),0)/100;total+=annual;\n const tr=body.insertRow();for(const v of [h.name,h.amount.toFixed(2),h.percent.reduce((a,p)=>a+p,0)/100,annual.toFixed(2)])tr.insertCell().textContent=v;}\n document.getElementById(\'total\').textContent=Math.max(0,total-(Number(document.getElementById(\'discount\').value)||0)).toFixed(2);\n}\ndocument.querySelectorAll(\'select,#discount\').forEach(x=>x.addEventListener(\'input\',calc));calc();\ndocument.getElementById(\'photo\').addEventListener(\'change\',function(){const p=document.getElementById(\'photoPreview\');if(this.files[0]){p.src=URL.createObjectURL(this.files[0]);p.style.display=\'block\';}});\n</script></body></html>'

# ================= UPCOMING SESSION ADMISSION =================
from datetime import timezone
from dynamic_structure import money, annual
from pymongo.errors import PyMongoError

def planned_scope(selected):
    if not session.get("user") or session.get("role") != "admin":
        abort(403)
    sid = session.get("school_id") or "SCHOOL001"
    db = master_collection.database
    if not db.academic_sessions.find_one({"school_id":sid,"session_name":selected,"status":"Upcoming"}):
        raise ValueError("Select an upcoming academic session.")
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
        selected=request.args.get("academic_session","")
        db, scope=planned_scope(selected)
        heads, structures, transport, routes=planned_config(db,scope)
        if not structures:
            return "Save complete class fee structures first.",400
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
        if profile["doa"]:
            profile["doa"]=datetime.strptime(profile["doa"],"%Y-%m-%d").strftime("%d-%m-%Y")
        col=db.student_sessions
        col.create_index([("school_id",1),("academic_session",1),("adm_code",1)],unique=True)
        while True:
            r=counters_collection.find_one_and_update({"_id":"adm_code"},{"$inc":{"seq":1}},upsert=True,return_document=ReturnDocument.AFTER)
            adm=f"ADM-{r['seq']:04d}"
            if not master_collection.find_one({"adm_code":adm}) and not col.find_one({"adm_code":adm}):
                break
        password=secrets.token_urlsafe(12)
        photo=request.files.get("photo")
        photo_path=save_photo(photos,photo,adm) if photo and photo.filename else None
        doc={**profile,**scope,"adm_code":adm,"class":cls,"sec":sec,"fee_heads":fees,"transport_stand":stand,"transport_charges":rate,"discount":discount,"gross_fee":gross,"total_fee":total,"previous_pending_fee":0,"paid_fee":0,"balance_fee":total,"status":"Planned","admission_type":"New","photo":photo_path,"password_hash":generate_password_hash(password),"created_at":datetime.now(timezone.utc),"created_by":session["user"]}
        col.insert_one(doc)
        return render_template_string("<h2>Planned admission saved</h2><p>Session: {{s}}</p><p>Admission: {{a}}</p><p>Student: {{n}}</p><p>Total fee: ₹{{t}}</p><p>Future parent password: {{p}}</p><p>Keep this password securely. Login and fee collection are not enabled until activation.</p><button onclick='window.print()'>Print</button> <a href='{{url_for(\"master_bp.index\")}}'>New Admission</a>",s=selected,a=adm,n=name,t=total,p=password),200,{"Cache-Control":"no-store"}
    except (ValueError,KeyError,TypeError) as e:
        return str(e),400
    except PyMongoError:
        return "Database save failed. Check planned records before retrying.",503

app.register_blueprint(master_bp)
