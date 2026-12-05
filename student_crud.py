from transport_schedule import transport_total

import os
import json
import math
import uuid
from io import BytesIO
from PIL import Image, ImageOps
from werkzeug.utils import secure_filename
from datetime import datetime
from flask import Blueprint, request, redirect, url_for, render_template_string, current_app
from db import master_collection
from student_photo_store import save_photo
photos = master_collection.database["students_photos"]

# ---------------- OPTIONAL DB COLLECTIONS ----------------
try:
    from db import transport_collection
except ImportError:
    transport_collection = None

try:
    from db import school_collection
except ImportError:
    school_collection = None

student_crud_bp = Blueprint("student_crud_bp", __name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FEE_FILE = os.path.join(BASE_DIR, "fee_data.json")

SECTIONS = ["A", "B", "C", "D", "E"]
CATEGORIES = ["GEN", "OBC", "SC", "ST", "EWS"]
GENDERS = ["Male", "Female", "Other"]
RELIGIONS = ["Hindu", "Sikh", "Muslim", "Christian", "Jain", "Other"]

MONTHLY_FIELDS = [
    "devl", "eclass", "science", "computer", "kgarten"
]

# ---------------- HELPERS ----------------


def student_photo_url(student):
    raw = str((student or {}).get("photo") or "").replace("\\", "/")
    if raw.startswith("mongodb:"):
        return url_for("master_bp.student_photo", adm_code=student["adm_code"])
    name = secure_filename(raw.rsplit("/", 1)[-1])
    return url_for("static", filename="uploads/" + name) if name else None


def save_student_photo(upload, adm_code):
    return save_photo(photos, upload, adm_code)


def number(value):
    try:
        result = float(str(value or 0).replace(",", "").strip())
        return result if math.isfinite(result) else 0.0
    except (ValueError, TypeError):
        return 0.0


def get_fee_data():
    try:
        with open(FEE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_classes():
    return list(get_fee_data().keys())


def get_transport_stands():
    try:
        if transport_collection is not None:
            return sorted([
                str(x) for x in
                transport_collection.distinct("stand") if x
            ])
    except Exception:
        pass
    return []


def get_transport_rates():
    if transport_collection is None:
        return {}
    return {str(r["stand"]): number(r.get("charges"))
            for r in transport_collection.find({}, {"stand": 1, "charges": 1})
            if r.get("stand")}


def find_student(adm_code):
    return master_collection.find_one({
        "adm_code": str(adm_code).strip().upper()
    })


def calculate_fees(data):
    admission = number(data.get("admission", data.get("admission_fee", 0)))
    annual = number(data.get("annual", data.get("annual_fee", 0)))
    tuition = number(data.get("tuition", data.get("tuition_fee", 0)))

    # These five heads are stored as annual amounts in MongoDB.
    other_annual = sum(
        number(data.get(field + "_fee"))
        for field in MONTHLY_FIELDS
    )

    transport = number(data.get("transport_charges"))
    discount = number(data.get("discount"))
    paid = number(data.get("paid_fee"))

    # Admission + Annual: once
    # Tuition: 12 months
    # Other heads: 12 months (stored annually)
    # Transport: 10.5 months
    total = (
        admission
        + annual
        + tuition * 12
        + other_annual
        + transport_total(data)
        - discount
    )

    total = round(max(0, total), 2)
    balance = round(max(0, total - paid), 2)

    return total, balance


def school_details():
    try:
        if school_collection is not None:
            return school_collection.find_one({}, {"_id": 0}) or {}
    except Exception:
        pass
    return {}


def monthly_value(student, field):
    # MongoDB stores these heads as yearly amounts.
    return round(number(student.get(field + "_fee")) / 12, 2)


# ---------------- FORM ----------------

PAGE = """
<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Modify Admission</title>

<style>
*{box-sizing:border-box}
body{margin:0;background:#edf2f8;font-family:Arial;color:#26364a}
.wrap{max-width:1100px;margin:25px auto;padding:12px}
.card{background:white;padding:24px;border-radius:14px;box-shadow:0 4px 20px #0001}
h2{color:#164879;margin-top:0}
h3{background:#eaf2fc;color:#174b7b;padding:11px;border-radius:7px;margin-top:23px}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
label{font-size:13px;font-weight:bold;display:block;margin-bottom:6px}
input,select,textarea{width:100%;padding:11px;border:1px solid #cbd5e1;border-radius:7px;font-size:14px;background:white}
textarea{min-height:65px}
button,.btn{border:0;padding:12px 18px;border-radius:7px;color:white;background:#1765ad;font-weight:bold;cursor:pointer;text-decoration:none;display:inline-block}
.green{background:#13834d}.orange{background:#e58a19}.dark{background:#46566c}
.search{display:flex;gap:10px;max-width:600px}
.search input{flex:1}
.info{padding:13px;background:#eff6ff;border-radius:7px;margin:15px 0}
.actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:20px}
.totalbox{background:#eaf8ef;border:1px solid #b9e4c7;padding:15px;border-radius:9px}
.totalbox input{font-weight:bold;font-size:17px}
@media(max-width:700px){.grid{grid-template-columns:1fr 1fr}}
@media(max-width:450px){.grid{grid-template-columns:1fr}.search{flex-direction:column}}
@media print{
body{background:white}.wrap{margin:0;padding:0}.card{box-shadow:none}
.no-print{display:none!important}
input,select,textarea{border:0;padding:3px;appearance:none}
h3{background:#eee!important;color:black!important;print-color-adjust:exact}
}
</style>
</head>

<body>
<div class="wrap">
<div class="card">

<h2>🎓 MODIFY STUDENT ADMISSION</h2>

<div class="no-print">
<form class="search" method="GET"
action="{{url_for('student_crud_bp.modify_admission')}}">
<input name="adm_code" placeholder="Enter Admission Code"
value="{{adm_code}}" required>
<button type="submit">FIND STUDENT</button>
</form>

{% if message %}
<div class="info">{{message}}</div>
{% endif %}
</div>

{% if student %}

<div class="info">
<strong>Admission No:</strong> {{student.get('adm_code')}}
&nbsp; | &nbsp;
<strong>Student:</strong> {{student.get('student_name','')}}
</div>

<form method="POST" enctype="multipart/form-data"
action="{{url_for('student_crud_bp.update_admission')}}">

<input type="hidden" name="adm_code"
value="{{student.get('adm_code')}}">

<h3>1. Student Details</h3>
<div class="info">
<label>Student Photo</label>
<img id="studentPhoto" src="{{ photo_url or '' }}" alt="Student photo" style="width:110px;height:130px;object-fit:cover;border-radius:8px;{% if not photo_url %}display:none{% endif %}">
<div class="no-print">
<label for="photo">Change Photo (JPG, PNG, WEBP; max 5 MB)</label>
<input type="file" id="photo" name="photo" accept="image/jpeg,image/png,image/webp">
<label style="margin-top:8px"><input type="checkbox" name="remove_photo" id="removePhoto" value="1" style="width:auto"> Remove Photo</label>
</div></div>
<div class="grid">

<div>
<label>Student Name</label>
<input name="student_name" required
value="{{student.get('student_name','')}}">
</div>

<div>
<label>Date of Birth</label>
<input name="dob" value="{{student.get('dob','')}}">
</div>

<div>
<label>Admission Date</label>
<input name="doa" value="{{student.get('doa','')}}">
</div>

<div>
<label>Gender</label>
<select name="gender">
{% for x in genders %}
<option value="{{x}}" {% if student.get('gender')==x %}selected{% endif %}>{{x}}</option>
{% endfor %}
</select>
</div>

<div>
<label>Religion</label>
<select name="religion">
<option value="">Select Religion</option>
{% for x in religions %}
<option value="{{x}}" {% if student.get('religion')==x %}selected{% endif %}>{{x}}</option>
{% endfor %}
</select>
</div>

<div>
<label>Category</label>
<select name="catg">
{% for x in categories %}
<option value="{{x}}" {% if student.get('catg')==x %}selected{% endif %}>{{x}}</option>
{% endfor %}
</select>
</div>

<div>
<label>Class</label>
<select name="class" id="class" onchange="applyClassFees()" required>
{% for x in classes %}
<option value="{{x}}" {% if student.get('class')==x %}selected{% endif %}>{{x}}</option>
{% endfor %}
</select>
</div>

<div>
<label>Section</label>
<select name="sec">
{% for x in sections %}
<option value="{{x}}" {% if student.get('sec')==x %}selected{% endif %}>{{x}}</option>
{% endfor %}
</select>
</div>

<div>
<label>Blood Group</label>
<input name="blood_group" value="{{student.get('blood_group','')}}">
</div>

</div>

<h3>2. Father & Mother Details</h3>
<div class="grid">

<div>
<label>Father Name</label>
<input name="father_name" value="{{student.get('father_name','')}}">
</div>

<div>
<label>Father Occupation</label>
<input name="father_occupation" value="{{student.get('father_occupation','')}}">
</div>

<div>
<label>Father Contact</label>
<input name="contact" value="{{student.get('contact','')}}">
</div>

<div>
<label>Mother Name</label>
<input name="mother_name" value="{{student.get('mother_name','')}}">
</div>

<div>
<label>Mother Occupation</label>
<input name="mother_occupation" value="{{student.get('mother_occupation','')}}">
</div>

<div>
<label>Alternate Contact</label>
<input name="alternate_contact" value="{{student.get('alternate_contact','')}}">
</div>

<div>
<label>Sibling Name</label>
<input name="sibling_name" value="{{student.get('sibling_name','')}}">
</div>

<div>
<label>Sibling Class</label>
<input name="sibling_class" value="{{student.get('sibling_class','')}}">
</div>

<div style="grid-column:1/-1">
<label>Address</label>
<textarea name="address">{{student.get('address','')}}</textarea>
</div>

</div>

<h3>3. Transport Details</h3>
{% if scheduled_transport is not none %}<div class="info">Use <a href="{{url_for('transport_bp.student_transport', adm_code=student.get('adm_code'))}}">Transport Management</a> for effective-month changes.</div>{% endif %}
<div class="grid">

<div>
<label>Transport Stand</label>
<select name="transport_stand" id="transport_stand" {% if scheduled_transport is not none %}disabled{% endif %}>
<option value="NIL">NIL</option>
{% for x in stands %}
<option value="{{x}}" {% if student.get('transport_stand')==x %}selected{% endif %}>{{x}}</option>
{% endfor %}
</select>
</div>

<div>
<label>Monthly Transport Charges</label>
<input type="number" step="0.01" name="transport_charges" id="transport_charges" min="0" {% if scheduled_transport is not none %}disabled{% endif %}
value="{{student.get('transport_charges',0)}}">
</div>

<div>
<label>Bus Number</label>
<input name="bus_no" {% if scheduled_transport is not none %}disabled{% endif %} value="{{student.get('bus_no',student.get('bus_number',''))}}">
</div>

</div>

<h3>4. Fee Details (₹)</h3>
<div class="grid">

<div>
<label>Admission Fee (One Time)</label>
<input type="number" step="0.01" name="admission" id="admission"
value="{{student.get('admission',student.get('admission_fee',0))}}">
</div>

<div>
<label>Annual Fee (One Time)</label>
<input type="number" step="0.01" name="annual" id="annual"
value="{{student.get('annual',student.get('annual_fee',0))}}">
</div>

<div>
<label>Monthly Tuition Fee</label>
<input type="number" step="0.01" name="tuition" id="tuition"
value="{{student.get('tuition',student.get('tuition_fee',0))}}">
</div>

{% for field in monthly_fields %}
<div>
<label>{{field.replace('_',' ').title()}} (Monthly)</label>
<input type="number" step="0.01"
name="{{field}}" id="{{field}}"
value="{{monthly_values[field]}}">
</div>
{% endfor %}

<div>
<label>Discount (Yearly)</label>
<input type="number" step="0.01"
name="discount" id="discount"
value="{{student.get('discount',0)}}">
</div>

</div>

<h3>5. Fee Summary</h3>
<div class="grid totalbox">

<div>
<label>Total Fee (₹)</label>
<input id="total_display" readonly>
</div>

<div>
<label>Already Paid (₹)</label>
<input id="paid_display" readonly
value="{{student.get('paid_fee',0)}}">
</div>

<div>
<label>Balance Fee (₹)</label>
<input id="balance_display" readonly>
</div>

</div>

<div class="info">
Admission + Annual = Once yearly |
Tuition and other heads = 12 months |
Transport = 10.5 months.
<br>
Existing payment records are not modified.
</div>

<div class="actions no-print">
<button type="submit" class="green">💾 UPDATE ADMISSION</button>

<a class="btn orange" target="_blank"
href="{{url_for('student_crud_bp.print_admission',adm_code=student.get('adm_code'))}}">
🖨 PRINT FORM
</a>

<a class="btn dark"
href="{{url_for('student_crud_bp.modify_admission')}}">
NEW SEARCH
</a>
</div>

</form>
{% endif %}

</div>
</div>

<script>
const photoInput = document.getElementById("photo");
if (photoInput) {
    const preview = document.getElementById("studentPhoto");
    const remove = document.getElementById("removePhoto");
    const original = preview.getAttribute("src");
    let objectUrl = null;
    function refreshPhoto() {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        objectUrl = photoInput.files[0] ? URL.createObjectURL(photoInput.files[0]) : null;
        const src = remove.checked ? "" : (objectUrl || original);
        preview.src = src;
        preview.style.display = src ? "block" : "none";
    }
    photoInput.addEventListener("change", () => { remove.checked = false; refreshPhoto(); });
    remove.addEventListener("change", () => { if (remove.checked) photoInput.value = ""; refreshPhoto(); });
}
const FEE_DATA = {{fee_rates|tojson}};
const TRANSPORT_RATES = {{transport_rates|tojson}};
const transportStand = document.getElementById("transport_stand");
if (transportStand && !transportStand.disabled) {
    transportStand.addEventListener("change", function(){
        const charges = document.getElementById("transport_charges");
        if (this.value === "NIL") charges.value = 0;
        else if (Object.prototype.hasOwnProperty.call(TRANSPORT_RATES, this.value))
            charges.value = TRANSPORT_RATES[this.value];
        calculateTotal();
    });
}

function val(name){
    let el=document.querySelector('[name="'+name+'"]');
    return el ? (parseFloat(el.value)||0) : 0;
}

function calculateTotal(){
    if (!document.getElementById("total_display")) return;
    let total =
        val("admission") +
        val("annual") +
        val("tuition")*12 +
        val("devl")*12 +
        val("eclass")*12 +
        val("science")*12 +
        val("computer")*12 +
        val("kgarten")*12 +
        ({{ scheduled_transport|tojson }} !== null ? {{ scheduled_transport|tojson }} : val("transport_charges")*10.5) -
        val("discount");

    let paid=parseFloat(document.getElementById("paid_display")?.value)||0;

    document.getElementById("total_display").value =
        Math.max(0,total).toFixed(2);

    document.getElementById("balance_display").value =
        Math.max(0,total-paid).toFixed(2);
}

function applyClassFees(){
    let cls=document.getElementById("class").value;
    let fees=FEE_DATA[cls] || {};

    ["admission","annual","tuition"].forEach(function(key){
        let el=document.getElementById(key);
        if(el && fees[key]!==undefined){
            el.value=fees[key];
        }
    });

    ["devl","eclass","science","computer","kgarten"].forEach(function(key){
        let el=document.getElementById(key);
        if(el && fees[key]!==undefined) el.value=fees[key];
    });
    calculateTotal();
}

document.querySelectorAll(
    'input[type="number"]'
).forEach(function(el){
    el.addEventListener("input",calculateTotal);
});

document.addEventListener("DOMContentLoaded",calculateTotal);
</script>

</body>
</html>
"""


# ---------------- MODIFY ADMISSION ----------------

@student_crud_bp.route("/mastmodi/", methods=["GET"])
@student_crud_bp.route("/modify", methods=["GET"])
def modify_admission():

    adm_code = request.args.get("adm_code", "").strip().upper()
    student = find_student(adm_code) if adm_code else None

    message = "Student details updated successfully." if request.args.get("updated") == "1" and student else ""
    if adm_code and not student:
        message = "Student not found. Please check Admission Code."

    monthly_values = {}

    if student:
        for field in MONTHLY_FIELDS:
            monthly_values[field] = monthly_value(student, field)

    return render_template_string(
        PAGE,
        student=student,
        photo_url=student_photo_url(student),
        scheduled_transport=transport_total(student) if student and isinstance(student.get("transport_monthly_rates"), dict) else None,
        adm_code=adm_code,
        message=message,
        classes=list(dict.fromkeys(get_classes() + ([student.get("class")] if student and student.get("class") else []))),
        fee_rates=get_fee_data(),
        transport_rates=get_transport_rates(),
        sections=SECTIONS,
        categories=CATEGORIES,
        genders=GENDERS,
        religions=RELIGIONS,
        stands=list(dict.fromkeys(get_transport_stands() + ([student.get("transport_stand")] if student and student.get("transport_stand") not in (None, "", "NIL") else []))),
        monthly_fields=MONTHLY_FIELDS,
        monthly_values=monthly_values
    )


# ---------------- UPDATE ADMISSION ----------------

@student_crud_bp.route("/update", methods=["POST"])
@student_crud_bp.route("/modify/update", methods=["POST"])
def update_admission():

    adm_code = request.form.get("adm_code", "").strip().upper()
    old = find_student(adm_code)

    if not old:
        return "Student not found", 404

    cls = request.form.get("class", "").strip()
    if not cls or not request.form.get("student_name", "").strip():
        return "Student name and class are required.", 400
    for field in ["admission", "annual", "tuition", "transport_charges", "discount"] + MONTHLY_FIELDS:
        if field in request.form:
            try:
                amount = float(request.form[field])
                if not math.isfinite(amount) or amount < 0:
                    raise ValueError()
            except ValueError:
                return "Invalid fee amount: " + field, 400
    fee_rates = get_fee_data()

    update = {}

    text_fields = [
        "student_name", "dob", "doa", "gender", "religion",
        "catg", "class", "sec", "blood_group",
        "father_name", "father_occupation",
        "mother_name", "mother_occupation",
        "contact", "alternate_contact",
        "sibling_name", "sibling_class", "address",
        "transport_stand", "bus_no"
    ]

    for field in text_fields:
        if field in request.form:
            update[field] = request.form.get(field, "").strip()

    # Class change: apply official admission, annual and tuition rates.
    old_class = old.get("class", "")
    changed_class = cls != old_class

    if changed_class and cls in fee_rates:
        update["admission"] = number(fee_rates[cls].get("admission"))
        update["annual"] = number(fee_rates[cls].get("annual"))
        update["tuition"] = number(fee_rates[cls].get("tuition"))
    else:
        for field in ["admission", "annual", "tuition"]:
            if field in request.form:
                update[field] = number(request.form.get(field))

    # Keep legacy fee aliases synchronized when present.
    for field in ("admission", "annual", "tuition"):
        if field in update and field + "_fee" in old:
            update[field + "_fee"] = update[field]

    # Monthly additional heads are stored annually in MongoDB.
    for field in MONTHLY_FIELDS:
        if field in request.form:
            rate = fee_rates.get(cls, {}).get(field) if changed_class else None
            monthly = number(rate if rate is not None else request.form.get(field))
            if monthly != monthly_value(old, field) or rate is not None:
                update[field + "_fee"] = round(monthly * 12, 2)

    for field in ["transport_charges", "discount"]:
        if field in request.form:
            update[field] = number(request.form.get(field))

    if isinstance(old.get("transport_monthly_rates"), dict):
        for key in ("transport_charges", "transport_stand", "bus_no"):
            if key in update and str(update[key]) != str(old.get(key, "NIL" if key == "transport_stand" else "")):
                if key == "transport_charges" and number(update[key]) == number(old.get(key)):
                    continue
                return "Use Transport Management for effective-month changes.", 400
    if not isinstance(old.get("transport_monthly_rates"), dict):
        if update.get("transport_stand") == "NIL":
            update["transport_charges"] = 0
        if "bus_no" in update:
            update["bus_number"] = update["bus_no"]
        if "transport_charges" in update:
            update["transport_total"] = round(update["transport_charges"] * 10.5, 2)
    # Preserve existing payment amount and payment history.
    fee_data = dict(old)
    fee_data.update(update)

    total, balance = calculate_fees(fee_data)

    update["total_fee"] = total
    update["balance_fee"] = balance
    update["updated_at"] = datetime.now().strftime("%d-%m-%Y %H:%M:%S")

    upload = request.files.get("photo")
    if upload and upload.filename:
        try:
            update["photo"] = save_student_photo(upload, adm_code)
        except ValueError as exc:
            return str(exc), 400
    elif request.form.get("remove_photo") == "1":
        update["photo"] = None

    master_collection.update_one(
        {"_id": old["_id"]},
        {"$set": update}
    )

    if update.get("photo", "unchanged") is None:
        photos.delete_one({"_id": adm_code})
    return redirect(
        url_for("student_crud_bp.modify_admission", adm_code=adm_code, updated=1)
    )


# ---------------- PRINT REGISTRATION FORM ----------------

@student_crud_bp.route("/print/<adm_code>")
def print_admission(adm_code):

    student = find_student(adm_code)

    if not student:
        return "Student not found", 404

    school = school_details()

    monthly = {
        field: monthly_value(student, field)
        for field in MONTHLY_FIELDS
    }

    details = [
        ("Admission No", student.get("adm_code")),
        ("Student Name", student.get("student_name")),
        ("Date of Birth", student.get("dob")),
        ("Admission Date", student.get("doa")),
        ("Gender", student.get("gender")),
        ("Religion", student.get("religion")),
        ("Category", student.get("catg")),
        ("Class", student.get("class")),
        ("Section", student.get("sec")),
        ("Blood Group", student.get("blood_group"))
    ]

    parents = [
        ("Father Name", student.get("father_name")),
        ("Father Occupation", student.get("father_occupation")),
        ("Mother Name", student.get("mother_name")),
        ("Mother Occupation", student.get("mother_occupation")),
        ("Contact", student.get("contact")),
        ("Alternate Contact", student.get("alternate_contact")),
        ("Sibling Name", student.get("sibling_name")),
        ("Sibling Class", student.get("sibling_class")),
        ("Address", student.get("address"))
    ]

    fees = [
        ("Admission Fee", student.get("admission", student.get("admission_fee", 0))),
        ("Annual Fee", student.get("annual", student.get("annual_fee", 0))),
        ("Monthly Tuition", student.get("tuition", student.get("tuition_fee", 0))),
        ("Monthly Development", monthly["devl"]),
        ("Monthly E-Class", monthly["eclass"]),
        ("Monthly Science", monthly["science"]),
        ("Monthly Computer", monthly["computer"]),
        ("Monthly KGarten", monthly["kgarten"]),
        ("Transport Stand", student.get("transport_stand")),
        ("Bus Number", student.get("bus_no")),
        ("Monthly Transport", student.get("transport_charges", 0)),
        ("Discount", student.get("discount", 0)),
        ("Total Fee", student.get("total_fee", 0)),
        ("Paid Fee", student.get("paid_fee", 0)),
        ("Balance Fee", student.get("balance_fee", 0))
    ]

    return render_template_string("""
<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<title>Student Registration</title>
<style>
body{font-family:Arial;margin:25px;color:#222}
header{text-align:center;border-bottom:2px solid #333;padding:10px}
h3{background:#eaf0f6;padding:9px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:9px}
.item{border-bottom:1px solid #ddd;padding:8px}
b{display:inline-block;min-width:150px}
button{padding:10px 22px;background:#1765ad;color:white;border:0;cursor:pointer}
@media print{.no-print{display:none}}
</style>
</head>
<body>

<header>
<h2>{{school.get('school_name',school.get('name','SCHOOL'))}}</h2>
<p>{{school.get('address','')}}</p>
<p>{{school.get('phone','')}}</p>
<h3>STUDENT REGISTRATION FORM</h3>
</header>

<h3>Student Details</h3>
{% if photo_url %}<img src="{{ photo_url }}" alt="Student photo" style="width:95px;height:115px;object-fit:cover;float:right;margin:0 0 10px 12px">{% endif %}
<div class="grid">
{% for k,v in details %}
<div class="item"><b>{{k}}:</b> {{v or '-'}}</div>
{% endfor %}
</div>

<h3>Parent Details</h3>
<div class="grid">
{% for k,v in parents %}
<div class="item"><b>{{k}}:</b> {{v or '-'}}</div>
{% endfor %}
</div>

<h3>Transport & Fee Details</h3>
<div class="grid">
{% for k,v in fees %}
<div class="item"><b>{{k}}:</b> {{v or 0}}</div>
{% endfor %}
</div>

<br><br>
<div class="grid">
<div>Parent Signature: __________________</div>
<div>Principal Signature: ________________</div>
</div>

<br>
<div class="no-print">
<button onclick="window.print()">PRINT</button>
</div>
</body>
</html>
""", student=student, school=school, photo_url=student_photo_url(student),
                                  details=details, parents=parents, fees=fees)


# ---------------- DASHBOARD COMPATIBILITY ----------------

@student_crud_bp.route("/")
@student_crud_bp.route("/home")
def home():
    return redirect(url_for("student_crud_bp.modify_admission"))
