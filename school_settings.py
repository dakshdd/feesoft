import secrets
import base64
import re
from flask import Blueprint, request, session, abort, render_template_string, redirect, url_for
from db import school_collection, get_school

school_settings_bp = Blueprint("school_settings", __name__)
FIELDS = {"school_name":"School Name", "address":"School Address", "email":"Email", "phone":"Phone Number", "whatsapp":"WhatsApp Number", "website":"Website", "affiliation_no":"Affiliation Number"}

@school_settings_bp.route("/", methods=["GET","POST"])
def index():
    if not session.get("user") or session.get("role") != "admin":
        abort(403)
    sid = session.get("school_id") or "SCHOOL001"
    session.setdefault("school_settings_csrf", secrets.token_urlsafe(32))
    error = ""
    if request.method == "POST":
        if not secrets.compare_digest(session["school_settings_csrf"], request.form.get("csrf","")):
            abort(403)
        values = {k:request.form.get(k,"").strip() for k in FIELDS}
        if not values["school_name"] or any(len(v)>500 for v in values.values()):
            error = "School name is required; maximum 500 characters per field."
        elif values["email"] and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", values["email"]):
            error = "Invalid email address."
        photo = request.files.get("logo")
        if photo and photo.filename:
            raw = photo.stream.read(1024*1024+1)
            mime = "image/png" if raw.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg" if raw.startswith(b"\xff\xd8\xff") else ""
            if not mime or len(raw)>1024*1024:
                error = "Upload a PNG or JPEG up to 1 MB."
            else:
                values["logo"] = "data:"+mime+";base64,"+base64.b64encode(raw).decode("ascii")
        if not error:
            try:
                result = school_collection.update_one({"school_id":sid},{"$set":values},upsert=True)
                stored = get_school(sid)
                if result.acknowledged and all(stored.get(k) == v for k,v in values.items()):
                    return redirect(url_for(".index", saved=1))
                error = "Database save could not be verified."
            except Exception:
                error = "Database save failed. Check MongoDB connection."

    return render_template_string(TEMPLATE, school=get_school(sid), fields=FIELDS, sid=sid, csrf=session["school_settings_csrf"], error=error, saved=request.args.get("saved")=="1")

TEMPLATE = """
<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{font:15px Arial;background:#f4f6fa;color:#24354a;margin:0;padding:24px}main{max-width:850px;margin:auto;background:white;padding:24px;border-radius:12px}form{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:16px}label{display:block;font-weight:bold}input{box-sizing:border-box;width:100%;padding:10px;margin-top:6px;border:1px solid #bbc6d5;border-radius:6px}button{background:#174c85;color:white;border:0;padding:12px;border-radius:6px;cursor:pointer}.wide{grid-column:1/-1}img{max-width:120px;max-height:100px}.error{color:#b91c1c}.ok{color:#15803d}
</style></head><body><main><h1>School Settings</h1><p>School code: {{sid}}</p>
{% if error %}<p class="error">{{error}}</p>{% elif saved %}<p class="ok">School settings saved successfully.</p>{% endif %}
<form method="post" enctype="multipart/form-data"><input type="hidden" name="csrf" value="{{csrf}}">
{% for key,label in fields.items() %}<label>{{label}}<input name="{{key}}" maxlength="500" value="{{school.get(key,'')}}" {% if key=='school_name' %}required{% endif %}></label>{% endfor %}
<label class="wide">School Logo (PNG/JPG, max 1 MB)<input type="file" name="logo" accept="image/png,image/jpeg"></label>
{% if school.get('logo') %}<div class="wide"><img src="{{school.logo}}" alt="School logo"></div>{% endif %}
<button class="wide">Save School Settings</button></form></main></body></html>
"""
