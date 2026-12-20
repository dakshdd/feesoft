"""School-scoped logo storage and print branding. Never store image bytes in receipt records."""
import io, hashlib, base64
from PIL import Image, ImageOps, UnidentifiedImageError
from school_wing_receipts import FIELDS, config, find_group, receipt_branding

MAX_UPLOAD=1024*1024
MAX_PNG=240*1024

def save_logo(db,sid,file):
    raw=file.stream.read(MAX_UPLOAD+1)
    if not raw or len(raw)>MAX_UPLOAD:raise ValueError("Upload a PNG or JPEG logo of at most 1 MB.")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            if img.format not in ("PNG","JPEG") or img.width*img.height>4_000_000:
                raise ValueError("Logo must be PNG/JPEG, maximum 4 megapixels.")
            img.load()
            image=ImageOps.exif_transpose(img).convert("RGBA")
            image.thumbnail((320,160),Image.Resampling.LANCZOS)
            out=io.BytesIO();image.save(out,format="PNG",optimize=True);png=out.getvalue()
    except (UnidentifiedImageError,OSError,Image.DecompressionBombError) as exc:
        raise ValueError("Invalid or damaged logo image.") from exc
    if len(png)>MAX_PNG:raise ValueError("Logo is too complex. Use a smaller image.")
    ref=sid+":"+hashlib.sha256(png).hexdigest()
    db.school_wing_logos.update_one({"_id":ref,"school_id":sid},{"$setOnInsert":{"png":png}},upsert=True)
    return ref

def logo_data(db,sid,ref):
    if not isinstance(ref,str) or not ref.startswith(sid+":"):return ""
    doc=db.school_wing_logos.find_one({"_id":ref,"school_id":sid},{"png":1})
    png=doc.get("png") if doc else None
    if not isinstance(png,bytes) or len(png)>MAX_PNG or not png.startswith(b"\x89PNG\r\n\x1a\n"):return ""
    if ref!=sid+":"+hashlib.sha256(png).hexdigest():return ""
    return "data:image/png;base64,"+base64.b64encode(png).decode("ascii")

def print_branding(db,student,default=None):
    if not student:return dict(default or {})
    sid=student["school_id"]
    if default is None:default=db.school_master.find_one({"school_id":sid}) or {}
    result=dict(default)
    g=find_group(config(db,sid),student.get("class"))
    if g:
        for field in FIELDS:result[field]=g.get(field,"")
        result["name"]=g["school_name"];result["school_address"]=g["address"];result["school_phone"]=g.get("phone","")
        result["logo_data"]=logo_data(db,sid,g.get("logo_id"))
    else:result["logo_data"]=""
    return result

def payment_branding(db,sid,payment,default=None):
    result=dict(receipt_branding(payment,default))
    snapshot=payment.get("receipt_school_snapshot") or {}
    result["logo_data"]=logo_data(db,sid,snapshot.get("logo_id"))
    return result
