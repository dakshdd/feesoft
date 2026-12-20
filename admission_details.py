"""Admission registration fields, validation and restricted document storage."""
from datetime import datetime, timezone
from io import BytesIO
from uuid import uuid4

from admission_policy import ADMISSION_CATEGORIES, is_ews
from dynamic_structure import money
from fee_heads import MONTHS

FIELD_GROUPS = [
    ("Student Information", [
        ("student_name","Student Name *"), ("dob","Date of Birth"), ("doa","Admission Date"),
        ("gender","Gender"), ("catg","Category"), ("religion","Religion"),
        ("blood_group","Blood Group"), ("nationality","Nationality"), ("mother_tongue","Mother Tongue"),
        ("roll_no","Roll Number"), ("aadhaar_no","Student Aadhaar Number"), ("pen_number","Student PEN Number"),
        ("apaar_id","APAAR ID"), ("medical_condition","Medical Condition / Allergy"), ("special_needs","Special Needs / Disability"),
        ("special_needs_details","Support Requirements (if any)")]),
    ("Previous School Information", [
        ("previous_school","Previous School Name"), ("previous_class","Previous Class"),
        ("tc_number","Transfer Certificate Number"), ("tc_date","TC Date"),
        ("previous_result","Previous Result / Percentage")]),
    ("Father Details", [
        ("father_name","Father Name"), ("father_mobile","Father Mobile Number"),
        ("father_occupation","Father Occupation"), ("father_aadhaar","Father Aadhaar Number"),
        ("father_salary","Father Monthly Salary (₹)"), ("father_education","Father Education")]),
    ("Mother Details", [
        ("mother_name","Mother Name"), ("mother_mobile","Mother Mobile Number"),
        ("mother_occupation","Mother Occupation"), ("mother_aadhaar","Mother Aadhaar Number"),
        ("mother_salary","Mother Monthly Salary (₹)"), ("mother_education","Mother Education")]),
    ("Contact, Guardian and Address", [
        ("contact","Primary Contact Number"), ("alternate_contact","Alternate Contact Number"),
        ("emergency_contact","Emergency Contact Number"), ("parent_email","Parent Email ID"),
        ("guardian_name","Local Guardian Name"), ("guardian_mobile","Local Guardian Mobile"),
        ("sibling_name","Sibling Name"), ("sibling_class","Sibling Class"),
        ("address","Correspondence Address"), ("permanent_address","Permanent Address")]),
]
PROFILE_FIELDS = [k for _, fields in FIELD_GROUPS for k, _ in fields]
TEXT_CHOICES = {
    "gender": ["Male", "Female", "Other"],
    "catg": list(ADMISSION_CATEGORIES),
    "religion": ["Hindu", "Sikh", "Muslim", "Christian", "Jain", "Buddhist", "Other"],
    "blood_group": ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-", "Unknown"],
    "nationality": ["Indian", "Other"],
    "special_needs": ["No", "Yes", "Prefer not to disclose"],
    "concession_type": ["None", "Staff", "Sibling", "Merit", "Financial Assistance", "Other"],
}
LONG_FIELDS = {"medical_condition", "special_needs_details", "address", "permanent_address", "remarks", "concession_reason"}
DATE_FIELDS = {"doa", "dob", "tc_date"}
AMOUNT_FIELDS = {"father_salary", "mother_salary", "security_deposit"}
ID_FIELDS = {"aadhaar_no", "father_aadhaar", "mother_aadhaar", "pen_number", "apaar_id"}
DOCUMENT_TYPES = [
    ("birth_certificate", "Birth Certificate"), ("student_aadhaar", "Student Aadhaar Card"),
    ("parent_aadhaar", "Parent Aadhaar Card"), ("transfer_certificate", "Transfer Certificate"),
    ("previous_report", "Previous Class Report Card"), ("address_proof", "Address Proof"),
    ("category_certificate", "Category / EWS Certificate"), ("student_photo", "Student Photograph"),
]
ADMISSION_STATES = {"Pending": "Pending", "Confirmed": "Active", "Rejected": "Rejected"}
EDITABLE_STATES = ("Active", "Pending", "Rejected")
TRANSPORT_PROFILE = ("transport_required", "transport_route_number", "pickup_point", "drop_point", "transport_start_month")
OFFICE_PROFILE = ("inquiry_number", "remarks", "admission_taken_by", "admission_approved_by", "admission_status")
FEE_PROFILE = ("concession_type", "concession_reason", "concession_approved_by", "security_deposit")
MAX_DOC = 3 * 1024 * 1024
MAX_TOTAL = 12 * 1024 * 1024


def date_value(value):
    if not value:
        return ""
    for fmt in ("%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(str(value), fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError("Enter a valid date.")


def input_date(value):
    try:
        return date_value(value)
    except ValueError:
        return ""


def mask_id(value):
    x = str(value or "")
    return ("•" * max(0, len(x)-4) + x[-4:]) if x else ""


def read_text(form, key, old=None, maxlen=180):
    value = str(form.get(key, (old or {}).get(key, "")) or "").strip()
    if len(value) > maxlen:
        raise ValueError(f"{key.replace('_',' ').title()} is too long (maximum {maxlen} characters).")
    return value


def profile_values(form, old=None):
    old = old or {}
    out = {}
    for k in PROFILE_FIELDS:
        if k in AMOUNT_FIELDS:
            out[k] = money(form.get(k, old.get(k, 0)) or 0)
            continue
        v = read_text(form,k,old,1000 if k in LONG_FIELDS else 180)
        if k in DATE_FIELDS:
            v = date_value(v)
            if k == "doa" and v:
                v = datetime.strptime(v,"%Y-%m-%d").strftime("%d-%m-%Y")
        if k in {"aadhaar_no","father_aadhaar","mother_aadhaar"}:
            if v and v != str(old.get(k,"")) and (len(v)!=12 or not v.isascii() or not v.isdigit()):
                raise ValueError("Aadhaar numbers must contain 12 digits.")
        if k in TEXT_CHOICES and v and v not in TEXT_CHOICES[k] and v != old.get(k):
            if not (k=="catg" and v in ("General","Other")):
                raise ValueError(f"Invalid {k.replace('_',' ')}.")
        out[k]=v
    if not out["student_name"]:
        raise ValueError("Student name is required.")
    if not out["doa"]:
        from datetime import timedelta
        out["doa"]=datetime.now(timezone(timedelta(hours=5,minutes=30))).strftime("%d-%m-%Y")
    if not out["contact"]:
        out["contact"]=out["father_mobile"] or out["mother_mobile"] or out["guardian_mobile"]
    return out


def state_values(form, role, actor, old=None):
    old = old or {}
    prior = "Confirmed" if old.get("status") == "Active" else (old.get("admission_status") or (old.get("status") if old.get("status") in ("Pending","Rejected") else None))
    wanted = form.get("admission_status") or prior or ("Confirmed" if role=="admin" else "Pending")
    if wanted not in ADMISSION_STATES:
        raise ValueError("Invalid admission status.")
    if role != "admin":
        # New applications remain Pending. Existing status may be preserved but
        # a Clerk must never confirm, reject, or reopen an application.
        permitted_state = prior or "Pending"
        if wanted != permitted_state:
            raise ValueError("Only an administrator can change admission status.")
    if old.get("status")=="Active" and wanted!="Confirmed":
        raise ValueError("Confirmed students cannot be rejected here. Use the existing withdrawal/TC process.")
    return {
        "admission_status":wanted, "status":ADMISSION_STATES[wanted],
        "inquiry_number":read_text(form,"inquiry_number",old,80),
        "remarks":read_text(form,"remarks",old,1000),
        "admission_taken_by":old.get("admission_taken_by") or old.get("created_by") or actor,
        "admission_approved_by":(old.get("admission_approved_by","") if old.get("status")=="Active" else actor) if wanted=="Confirmed" else "",
    }


def concession_values(form, category, discount, role, actor, old=None):
    old=old or {}
    kind=read_text(form,"concession_type",old,80) or "None"
    reason=read_text(form,"concession_reason",old,1000)
    if is_ews(category):
        return {"concession_type":"EWS","concession_reason":"EWS category exemption","concession_approved_by": (old.get("concession_approved_by") or actor) if role=="admin" else (old.get("concession_approved_by","") if is_ews(old.get("catg","")) else ""), "security_deposit":0}
    if kind == "EWS": kind="None"
    if kind not in TEXT_CHOICES["concession_type"]:
        raise ValueError("Invalid fee concession type.")
    if discount > 0 and (kind=="None" or not reason):
        # Preserve concessions saved by older admission versions if unchanged.
        if not old or discount != old.get("discount",0):
            raise ValueError("Select concession type and enter a reason for a discount.")
    deposit=money(form.get("security_deposit",old.get("security_deposit",0)) or 0)
    approved=old.get("concession_approved_by","") if discount==old.get("discount",0) else ""
    if discount and role=="admin": approved=approved or actor
    return {"concession_type":kind,"concession_reason":reason,"concession_approved_by":approved if discount else "", "security_deposit":deposit}


def transport_profile(form, stand, old=None):
    old=old or {}
    month=form.get("transport_start_month",old.get("transport_start_month","April")) or "April"
    if month not in MONTHS: raise ValueError("Invalid transport starting month.")
    yes=stand not in ("","NIL",None)
    return {"transport_required":"Yes" if yes else "No",
            "transport_start_month":month if yes else "April",
            **{k:read_text(form,k,old,160) if yes else "" for k in ("transport_route_number","pickup_point","drop_point")}}


def transport_percent(percent, month):
    if month not in MONTHS: raise ValueError("Invalid transport starting month.")
    return {m:(v if MONTHS.index(m)>=MONTHS.index(month) else 0) for m,v in percent.items()}


def document_state(form, files, old, school_id, adm_code, actor, role):
    """Build metadata and new scoped blobs. No writes until all inputs validate."""
    metadata=dict(old or {})
    blobs=[]
    total=0
    if role!="admin":
        if any(files.get("doc_"+k) or form.get("verify_"+k) for k,_ in DOCUMENT_TYPES):
            raise ValueError("Document upload and verification require admin access.")
        return metadata,blobs
    from PIL import Image
    for k,label in DOCUMENT_TYPES:
        previous=metadata.get(k,{})
        current=dict(previous)
        upload=files.get("doc_"+k) if k!="student_photo" else None
        if upload and upload.filename:
            raw=upload.stream.read(MAX_DOC+1)
            total+=len(raw)
            if not raw or len(raw)>MAX_DOC or total>MAX_TOTAL:
                raise ValueError("Each document must be at most 3 MB, and all uploads at most 12 MB.")
            if raw.startswith(b"%PDF-"):
                mime,ext="application/pdf","pdf"
            else:
                try:
                    with Image.open(BytesIO(raw)) as image:
                        if image.format not in ("JPEG","PNG","WEBP") or image.width*image.height>20000000:
                            raise ValueError("Invalid image")
                        mime,ext={"JPEG":("image/jpeg","jpg"),"PNG":("image/png","png"),"WEBP":("image/webp","webp")}[image.format]
                        image.verify()
                except Exception:
                    raise ValueError(f"{label}: upload a valid PDF, JPG, PNG or WEBP file.")
            bid=uuid4().hex
            now=datetime.now(timezone.utc)
            blobs.append({"_id":bid,"school_id":school_id,"adm_code":adm_code,"document_key":k,"content_type":mime,"extension":ext,"data":raw,"uploaded_by":actor,"uploaded_at":now})
            current.update(file_id=bid,uploaded_at=now,uploaded_by=actor)
        checked=form.get("verify_"+k)=="1"
        # Replacements of previously verified files require a fresh review.
        if upload and upload.filename and previous.get("verified"): checked=False
        if checked:
            current.update(verified=True,verified_by=previous.get("verified_by") if previous.get("verified") and not (upload and upload.filename) else actor,
                           verified_at=previous.get("verified_at") if previous.get("verified") and not (upload and upload.filename) else datetime.now(timezone.utc))
        else:
            current.update(verified=False,verified_by="",verified_at=None)
        metadata[k]=current
    return metadata,blobs


def template_context():
    return dict(field_groups=FIELD_GROUPS, choices=TEXT_CHOICES, id_fields=ID_FIELDS,
                long_fields=LONG_FIELDS, date_fields=DATE_FIELDS, amount_fields=AMOUNT_FIELDS,
                input_date=input_date, mask_id=mask_id, doc_types=DOCUMENT_TYPES, months=MONTHS)
