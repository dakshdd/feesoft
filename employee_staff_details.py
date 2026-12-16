"""Schema, validation and private employee document uploads."""
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from uuid import uuid4
from PIL import Image

GROUPS = [
    ("Personal Information", [
        ("name","Full Name","text"),("dob","Date of Birth","date"),("gender","Gender","select"),
        ("blood_group","Blood Group","select"),("marital_status","Marital Status","select"),
        ("nationality","Nationality","text"),("father_spouse_name","Father / Spouse Name","text"),
        ("aadhaar_no","Aadhaar Number","text"),("pan_no","PAN Number","text")]),
    ("Contact and Address", [
        ("mobile","Mobile Number","tel"),("alternate_mobile","Alternate Mobile","tel"),("email","Email ID","email"),
        ("emergency_name","Emergency Contact Name","text"),("emergency_mobile","Emergency Mobile Number","tel"),
        ("emergency_relation","Emergency Contact Relation","text"),
        ("address","Correspondence Address","textarea"),("permanent_address","Permanent Address","textarea")]),
    ("Employment Information", [
        ("type","Employee Type","select"),("designation","Designation","text"),("department","Department","select"),
        ("employment_type","Employment Type","select"),("joining_date","Joining Date","date"),
        ("confirmation_date","Confirmation Date","date"),("leaving_date","Leaving Date","date"),
        ("status","Employment Status","select"),("employee_remarks","Office Remarks","textarea")]),
    ("Qualification and Experience", [
        ("qualification","Highest Qualification","text"),("specialization","Specialization / Stream","text"),
        ("professional_qualification","Professional Qualification / Training","text"),
        ("university","University / Institute","text"),("passing_year","Passing Year","number"),
        ("experience_years","Experience (Years)","number"),("previous_employer","Previous School / Employer","text")]),
    ("Teaching Assignment", [
        ("subject","Primary Subject","select"),("class","Assigned Class","select"),("section","Section","select"),
        ("additional_subjects","Additional Subjects","text"),("responsibilities","Additional Responsibilities","textarea")]),
    ("Salary and Bank Details", [
        ("salary","Monthly Salary (₹)","number"),("bank_name","Bank Name","text"),
        ("account_holder","Account Holder Name","text"),("bank_account","Bank Account Number","text"),
        ("ifsc","IFSC Code","text"),("bank_branch","Bank Branch","text"),
        ("uan","UAN (PF)","text"),("esi_no","ESI Number","text")])
]
FIELDS=[(k,label,kind) for _,group in GROUPS for k,label,kind in group]
CHOICES={
    "type":["Teacher","Staff"],"gender":["Male","Female","Other"],"status":["Active","Inactive"],
    "blood_group":["A+","A-","B+","B-","AB+","AB-","O+","O-","Unknown"],
    "marital_status":["Single","Married","Other","Prefer not to disclose"],
    "department":["Academic","Administration","Accounts","Transport","Library","IT","Support","Security","Housekeeping","Other"],
    "employment_type":["Permanent","Probation","Contract","Part-time","Temporary"],
}
DOCUMENTS=[
    ("aadhaar","Aadhaar Card"),("pan","PAN Card"),("qualification","Qualification Certificate"),
    ("professional","Professional / Training Certificate"),("experience","Experience Certificate"),
    ("appointment","Appointment Letter"),("police","Police Verification"),
    ("bank","Bank Proof / Cancelled Cheque"),("medical","Medical Certificate"),
    ("other","Other Document")
]
PRIVATE_FIELDS={"aadhaar_no","pan_no","bank_account","uan","esi_no"}
REQUIRED={"name","type","status"}
MAX_DOC=3*1024*1024
MAX_TOTAL=12*1024*1024


def mask(value):
    value=str(value or "")
    if not value:return ""
    return "•"*max(0,len(value)-4)+value[-4:]


def parse_date(value):
    if not value:return ""
    for fmt in ("%Y-%m-%d","%d-%m-%Y"):
        try:return datetime.strptime(str(value),fmt).date().isoformat()
        except ValueError:pass
    raise ValueError("Enter valid dates.")


def date_input(value):
    try:return parse_date(value)
    except ValueError:return ""


def amount(value,limit=10000000):
    try:
        n=Decimal(str(value or 0))
        if not n.is_finite() or n<0 or n>limit:raise ValueError()
        return float(n.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP))
    except (ValueError,InvalidOperation,TypeError):raise ValueError("Enter a valid non-negative amount.")


def profile(form,old=None,choices=None):
    old=old or {};choices=choices or CHOICES;out={}
    for key,label,kind in FIELDS:
        if key=="salary":
            out[key]=amount(form.get(key,old.get(key,0)));continue
        v=str(form.get(key,old.get(key,"")) or "").strip()
        if len(v)>(1000 if kind=="textarea" else 180):raise ValueError(label+" is too long.")
        if key in REQUIRED and not v:raise ValueError(label+" is required.")
        if kind=="date":v=parse_date(v)
        if kind=="select" and v and v not in choices.get(key,[]) and v!=old.get(key):
            raise ValueError("Select a valid "+label+".")
        if key=="aadhaar_no" and v and v!=old.get(key) and not re.fullmatch(r"[0-9]{12}",v):
            raise ValueError("Aadhaar must contain 12 digits.")
        if key=="pan_no" and v:
            v=v.upper()
            if v!=old.get(key) and not re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]",v):raise ValueError("Enter a valid PAN format.")
        if key=="ifsc" and v:
            v=v.upper()
            if v!=old.get(key) and not re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}",v):raise ValueError("Enter a valid IFSC format.")
        if key=="bank_account" and v and v!=old.get(key) and not re.fullmatch(r"[0-9]{5,30}",v):
            raise ValueError("Bank account number must contain 5 to 30 digits.")
        if key=="passing_year" and v:
            if not v.isascii() or not v.isdigit() or not 1900<=int(v)<=date.today().year+1:raise ValueError("Enter a valid passing year.")
        if key=="experience_years" and v:v=amount(v,80)
        out[key]=v
    if out["type"] not in ("Teacher","Staff") or out["status"] not in ("Active","Inactive"):raise ValueError("Invalid employee type or status.")
    if out["dob"] and out["dob"]>date.today().isoformat():raise ValueError("Date of birth cannot be in the future.")
    for key in ("confirmation_date","leaving_date"):
        if out[key] and out["joining_date"] and out[key]<out["joining_date"]:raise ValueError("Confirmation/leaving date cannot precede joining date.")
    if out["status"]=="Active" and out["leaving_date"]:raise ValueError("Set an employee with a leaving date to Inactive, or clear the leaving date.")
    return out


def prepare_docs(form,files,old,school_id,staff_id,actor):
    metadata=dict(old or {});blobs=[];total=0
    for key,label in DOCUMENTS:
        previous=metadata.get(key) or {};current=dict(previous)
        upload=files.get("doc_"+key)
        if upload and upload.filename:
            raw=upload.stream.read(MAX_DOC+1);total+=len(raw)
            if not raw or len(raw)>MAX_DOC or total>MAX_TOTAL:raise ValueError("Upload up to 3 MB per document and 12 MB total.")
            if raw.startswith(b"%PDF-"):mime,ext="application/pdf","pdf"
            else:
                try:
                    with Image.open(BytesIO(raw)) as im:
                        if im.format not in ("JPEG","PNG","WEBP") or im.width*im.height>20000000:raise ValueError()
                        mime,ext={"JPEG":("image/jpeg","jpg"),"PNG":("image/png","png"),"WEBP":("image/webp","webp")}[im.format]
                        im.verify()
                except Exception:raise ValueError(label+": upload a valid PDF, JPG, PNG or WEBP.")
            ident=uuid4().hex;now=datetime.now(timezone.utc)
            blobs.append({"_id":ident,"school_id":school_id,"staff_id":staff_id,"document_key":key,"content_type":mime,"extension":ext,"data":raw,"uploaded_by":actor,"uploaded_at":now})
            current.update(file_id=ident,uploaded_at=now,uploaded_by=actor)
        verified=form.get("verify_"+key)=="1"
        if upload and upload.filename and previous.get("verified"):verified=False
        if verified:
            current.update(verified=True,verified_by=previous.get("verified_by") if previous.get("verified") and not upload else actor,
                           verified_at=previous.get("verified_at") if previous.get("verified") and not upload else datetime.now(timezone.utc))
        else:current.update(verified=False,verified_by="",verified_at=None)
        metadata[key]=current
    return metadata,blobs
