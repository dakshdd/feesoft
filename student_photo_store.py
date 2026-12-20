from io import BytesIO
from datetime import datetime, timezone
from PIL import Image, ImageOps
from bson.binary import Binary
from flask import Response, abort


def save_photo(collection, upload, adm_code):
    raw = upload.stream.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024:
        raise ValueError("Photo must be 5 MB or smaller.")
    try:
        with Image.open(BytesIO(raw)) as image:
            if image.format not in ("JPEG", "PNG", "WEBP") or image.width * image.height > 20000000:
                raise ValueError("Invalid image")
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((480, 480))
            output = BytesIO()
            image.save(output, format="JPEG", quality=75, optimize=True)
    except Exception as exc:
        raise ValueError("Please upload a valid JPG, PNG or WEBP image.") from exc
    collection.replace_one({"_id": adm_code}, {"_id": adm_code, "adm_code": adm_code, "photo": Binary(output.getvalue()), "content_type": "image/jpeg", "updated_at": datetime.now(timezone.utc)}, upsert=True)
    return "mongodb:" + adm_code


def photo_response(collection, adm_code):
    doc = collection.find_one({"_id": adm_code})
    if not doc:
        abort(404)
    return Response(bytes(doc["photo"]), mimetype="image/jpeg", headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

# The caller must first resolve a student in the authorised school/session.
# Legacy static uploads are now served only through these scoped routes.
def _legacy_path(student):
    from pathlib import Path
    value = str(student.get("photo") or "").replace("\\", "/")
    if value.startswith("mongodb:") or not value:
        return None
    for prefix in ("static/uploads/", "/static/uploads/", "uploads/"):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    if "/" in value or value in (".", "..") or ":" in value:
        return None
    root = (Path(__file__).resolve().parent / "static" / "uploads").resolve()
    path = root / value
    if path.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp") or path.is_symlink() or not path.is_file():
        return None
    return path if path.resolve().parent == root else None

def _unique_school_photo(collection, student):
    return not collection.database.student_sessions.find_one({"adm_code":student["adm_code"], "school_id":{"$ne":student.get("school_id","SCHOOL001")}},{"_id":1})

def scoped_photo_available(collection, student):
    if not student or not student.get("photo") or not _unique_school_photo(collection,student):
        return False
    return bool(collection.find_one({"_id":student["adm_code"]},{"_id":1}) or _legacy_path(student))

def scoped_photo_response(collection, student, download=False):
    from flask import send_file
    if not student or not student.get("photo") or not _unique_school_photo(collection,student):
        abort(404)
    doc=collection.find_one({"_id":student["adm_code"]})
    if doc and doc.get("photo"):
        response=send_file(BytesIO(bytes(doc["photo"])),mimetype="image/jpeg",as_attachment=download,download_name="student-photo.jpg",max_age=0)
    else:
        path=_legacy_path(student)
        if not path:abort(404)
        response=send_file(path,as_attachment=download,max_age=0)
    response.headers.update({"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"})
    return response
