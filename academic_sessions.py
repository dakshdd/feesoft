import secrets
from datetime import datetime, timezone, timedelta
from flask import Blueprint, session, request, abort, render_template_string, redirect, url_for
from pymongo.errors import PyMongoError
from db import school_collection

academic_sessions_bp = Blueprint("academic_sessions", __name__)

def record(sid, year):
    return {"school_id": sid, "session_name": f"{year}-{year+1}",
            "start_date": f"{year}-04-01", "end_date": f"{year+1}-03-31",
            "start_year": year, "status": "Active" if year == 2026 else "Upcoming",
            "transport_month_percent": {m: (0 if m == "June" else 50 if m == "May" and year == 2026 else 100)
                for m in "April May June July August September October November December January February March".split()},
            "created_at": datetime.now(timezone.utc)}

@academic_sessions_bp.route("/", methods=["GET", "POST"])
def index():
    if not session.get("user") or session.get("role") != "admin":
        abort(403)
    sid = session.get("school_id") or "SCHOOL001"
    token = session.setdefault("academic_csrf", secrets.token_urlsafe(32))
    error = ""
    rows = []
    if request.method == "POST" and not secrets.compare_digest(token, request.form.get("csrf", "")):
        abort(403)
    try:
        if school_collection is None:
            raise RuntimeError("Database unavailable")
        col = school_collection.database["academic_sessions"]
        col.create_index([("school_id", 1), ("start_year", 1)], unique=True)
        col.update_one({"school_id": sid, "start_year": 2026}, {"$setOnInsert": record(sid, 2026)}, upsert=True)
        if request.method == "POST":
            try:
                year = int(request.form.get("year", ""))
                if not 2027 <= year <= 2099:
                    raise ValueError()
            except ValueError:
                error = "Enter a start year between 2027 and 2099."
            if not error:
                action = request.form.get("action", "create")
                if action == "delete":
                    current_year = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
                    active_year = current_year.year - (current_year.month < 4)
                    target = col.find_one({"school_id": sid, "start_year": year, "status": "Upcoming"})
                    if not target or year <= active_year:
                        error = "Only future upcoming sessions can be deleted."
                    else:
                        # Check common session references, including records without school_id.
                        refs = [target["_id"], str(target["_id"]), target["session_name"],
                                f"{year}-{str(year+1)[-2:]}", year, str(year)]
                        fields = ("academic_session", "academic_session_id", "session_id",
                                  "session_name", "session", "academic_year", "start_year")
                        query = {"$or": [{field: {"$in": refs}} for field in fields]}
                        db = school_collection.database
                        linked = any(db[name].find_one(query, {"_id": 1})
                                     for name in db.list_collection_names()
                                     if name != "academic_sessions" and not name.startswith("system."))
                        if linked:
                            error = "Session has linked records and cannot be deleted."
                        else:
                            result = col.delete_one({"_id": target["_id"], "school_id": sid,
                                                     "start_year": year, "status": "Upcoming"})
                            if result.deleted_count == 1:
                                return redirect(url_for(".index", deleted=1))
                            error = "Session could not be deleted."
                elif action == "create":
                    result = col.update_one({"school_id": sid, "start_year": year}, {"$setOnInsert": record(sid, year)}, upsert=True)
                    if result.upserted_id is None:
                        error = "This academic session already exists."
                    else:
                        return redirect(url_for(".index", saved=1))
                else:
                    abort(400)
        rows = list(col.find({"school_id": sid}).sort("start_year", 1))
        for row in rows:
            head = school_collection.database.fee_heads.find_one({"school_id":sid,"academic_session":row["session_name"],"code":"transport_fee"})
            if head:
                row["transport_month_percent"] = head["month_percent"] if head["active"] else dict.fromkeys(row["transport_month_percent"], 0)
    except (PyMongoError, RuntimeError):
        error = "Database operation failed. Please check MongoDB connectivity and indexes."
    return render_template_string(TEMPLATE, rows=rows, error=error, csrf=token, saved=request.args.get("saved") == "1", deleted=request.args.get("deleted") == "1", active_year=(lambda d: d.year - (d.month < 4))(datetime.now(timezone(timedelta(hours=5, minutes=30))).date()))

TEMPLATE = """
<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{font:15px Arial;background:#f4f6fa;color:#24354a;padding:20px}main{max-width:960px;margin:auto;background:white;padding:24px;border-radius:12px}input,button{padding:10px;border:1px solid #bbc6d5;border-radius:6px}button{background:#174c85;color:white;cursor:pointer}table{width:100%;border-collapse:collapse;margin-top:20px}td,th{text-align:left;padding:12px;border-bottom:1px solid #ddd}th{background:#eef3fa}.error{color:#b91c1c}.ok{color:#15803d}.scroll{overflow:auto}.delete{background:#b91c1c;border-color:#b91c1c}.locked{color:#64748b}
</style></head><body><main><h1>Academic Session Master</h1>
<p>April to March. New sessions are planning records only; existing fee calculations remain unchanged.</p>
{% if error %}<p class="error">{{error}}</p>{% elif saved %}<p class="ok">Academic session created successfully.</p>{% elif deleted %}<p class="ok">Academic session deleted successfully.</p>{% endif %}
<form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><label>Start year <input type="number" name="year" min="2027" max="2099" value="2027" required></label> <button>Create Session</button></form>
<div class="scroll"><table><thead><tr><th>Session</th><th>Start Date</th><th>End Date</th><th>Status</th><th>Transport months (planned)</th><th>Action</th></tr></thead><tbody>
{% for row in rows %}<tr><td>{{row.session_name}}</td><td>{{row.start_date}}</td><td>{{row.end_date}}</td><td>{{row.status}}</td><td>{{row.transport_month_percent.values()|sum / 100}}</td><td>{% if row.status == "Upcoming" and row.start_year > active_year and row.start_year >= 2027 %}
<form method="post" onsubmit="return confirm('Delete this upcoming academic session?');">
<input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="year" value="{{row.start_year}}">
<button class="delete" name="action" value="delete">Delete</button></form>
{% else %}<span class="locked">Locked</span>{% endif %}</td></tr>{% endfor %}
</tbody></table></div><p>Session activation and student promotion will be enabled after session-wise fee integration.</p></main></body></html>
"""
