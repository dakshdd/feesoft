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
