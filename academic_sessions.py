import secrets
from datetime import datetime, timezone, timedelta
from flask import Blueprint, session, request, abort, render_template_string, redirect, url_for
from pymongo.errors import PyMongoError
from db import school_collection

academic_sessions_bp = Blueprint("academic_sessions", __name__)

def record(sid, year):
    return {"school_id": sid, "session_name": f"{year}-{year+1}",
            "start_date": f"{year}-04-01", "end_date": f"{year+1}-03-31",
            "start_year": year, "status": "Active" if year == 2027 else "Upcoming",
            "transport_month_percent": {m: (0 if m == "June" else 50 if m == "May"  else 100)
                for m in "April May June July August September October November December January February March".split()},
            "created_at": datetime.now(timezone.utc)}

def ensure_active_session(db, sid):
    col = db.academic_sessions
    col.create_index([("school_id", 1), ("start_year", 1)], unique=True)
    active = list(col.find({"school_id": sid, "status": "Active", "start_year": {"$gte": 2027}}))
    if len(active) > 1:
        raise ValueError("Multiple active sessions. Resolve session configuration first.")
    if not active:
        col.update_one({"school_id": sid, "start_year": 2027}, {"$setOnInsert": record(sid, 2027)}, upsert=True)
        col.update_one({"school_id": sid, "start_year": 2027}, {"$set": {"status": "Active"}})
    col.update_many({"school_id": sid, "start_year": {"$lt": 2027}, "status": "Active"}, {"$set": {"status": "Archived"}})
    return col.find_one({"school_id": sid, "status": "Active", "start_year": {"$gte": 2027}})

def copy_settings(db, sid, source, target):
    # Copy missing configuration only; never overwrite existing settings.
    from copy import deepcopy
    from dynamic_structure import money
    from fee_heads import MONTHS
    src = {"school_id": sid, "academic_session": source}
    dst = {"school_id": sid, "academic_session": target}
    prepared = []
    for name, key in (("fee_heads", "code"), ("fee_structures", "class_key"), ("transport_fee_structures", "stand_key")):
        rows = list(db[name].find(src))
        if name != "transport_fee_structures" and not rows:
            raise ValueError("Configure source fee heads and class structures first.")
        for row in rows:
            identity = row[key]
            if name == "fee_heads":
                perc = row["month_percent"]
                if set(perc) != set(MONTHS) or any(not isinstance(v, int) or not 0 <= v <= 100 for v in perc.values()):
                    raise ValueError("Invalid source fee schedule.")
                fields = ("code", "name", "name_key", "frequency", "month_percent", "active", "system")
            elif name == "fee_structures":
                fields = ("class_key", "class_name", "amounts")
                for amount in row["amounts"].values(): money(amount)
            else:
                fields = ("stand_key", "stand", "charges", "active")
                money(row["charges"])
            values = {k: deepcopy(row[k]) for k in fields if k in row}
            prepared.append((name, key, identity, values))
    for name, key in (("fee_heads", "code"), ("fee_structures", "class_key"), ("transport_fee_structures", "stand_key")):
        db[name].create_index([("school_id",1),("academic_session",1),(key,1)], unique=True)
    db.fee_heads.create_index([("school_id",1),("academic_session",1),("name_key",1)], unique=True)
    count = 0
    now = datetime.now(timezone.utc)
    for name, key, identity, values in prepared:
        result = db[name].update_one({**dst,key:identity}, {"$setOnInsert":{**dst,**values,"created_at":now,"created_at_ist":now.astimezone(timezone(timedelta(hours=5,minutes=30))).isoformat(),"copied_from_session":source}}, upsert=True)
        count += int(result.upserted_id is not None)
    return count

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
        active = ensure_active_session(school_collection.database, sid)
        if request.method == "POST":
            try:
                year = int(request.form.get("year", ""))
                if not 2028 <= year <= 2099:
                    raise ValueError()
            except ValueError:
                error = "Enter a start year between 2028 and 2099."
            if not error:
                action = request.form.get("action", "create")
                if action == "copy":
                    target = col.find_one({"school_id":sid,"start_year":year,"status":"Upcoming"})
                    if not target or year != active["start_year"] + 1:
                        raise ValueError("Select the next upcoming session.")
                    count = copy_settings(school_collection.database, sid, active["session_name"], target["session_name"])
                    return redirect(url_for(".index", copied=count))
                elif action == "delete":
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
        rows = list(col.find({"school_id": sid, "start_year": {"$gte": 2027}}).sort("start_year", 1))
        for row in rows:
            head = school_collection.database.fee_heads.find_one({"school_id":sid,"academic_session":row["session_name"],"code":"transport_fee"})
            if head:
                row["transport_month_percent"] = head["month_percent"] if head["active"] else dict.fromkeys(row["transport_month_percent"], 0)
    except ValueError as e:
        error = str(e)
    except (PyMongoError, RuntimeError, KeyError, TypeError):
        error = "Database operation failed. Some settings may have been copied; reload and retry safely."
    return render_template_string(TEMPLATE, rows=rows, error=error, csrf=token, copied=request.args.get("copied", type=int), current=active if "active" in locals() else None, saved=request.args.get("saved") == "1", deleted=request.args.get("deleted") == "1", active_year=(lambda d: d.year - (d.month < 4))(datetime.now(timezone(timedelta(hours=5, minutes=30))).date()))

TEMPLATE = """
<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{font:15px Arial;background:#f4f6fa;color:#24354a;padding:20px}main{max-width:960px;margin:auto;background:white;padding:24px;border-radius:12px}input,button{padding:10px;border:1px solid #bbc6d5;border-radius:6px}button{background:#174c85;color:white;cursor:pointer}table{width:100%;border-collapse:collapse;margin-top:20px}td,th{text-align:left;padding:12px;border-bottom:1px solid #ddd}th{background:#eef3fa}.error{color:#b91c1c}.ok{color:#15803d}.scroll{overflow:auto}.delete{background:#b91c1c;border-color:#b91c1c}.locked{color:#64748b}
</style></head><body><main><h1>Academic Session Master</h1>
<p>April to March. 2027-28 is the first operational session. Future sessions are planning records.</p>
{% if error %}<p class="error">{{error}}</p>{% elif copied is not none %}<p class="ok">{{copied}} missing configuration records copied. Existing settings unchanged.</p>{% elif saved %}<p class="ok">Academic session created successfully.</p>{% elif deleted %}<p class="ok">Academic session deleted successfully.</p>{% endif %}
<form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><label>Start year <input type="number" name="year" min="2028" max="2099" value="2028" required></label> <button>Create Session</button></form>
<div class="scroll"><table><thead><tr><th>Session</th><th>Start Date</th><th>End Date</th><th>Status</th><th>Transport months (planned)</th><th>Action</th></tr></thead><tbody>
{% for row in rows %}<tr><td>{{row.session_name}}</td><td>{{row.start_date}}</td><td>{{row.end_date}}</td><td>{{row.status}}</td><td>{{row.transport_month_percent.values()|sum / 100}}</td><td>{% if row.status == "Upcoming" and row.start_year > active_year and row.start_year >= 2027 %}
{% if current and row.start_year == current.start_year + 1 %}<form method="post" onsubmit="return confirm('Copy missing fee settings from active session? Existing settings will not be overwritten.');"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="year" value="{{row.start_year}}"><button name="action" value="copy">Copy Fee Settings</button></form>{% endif %}
<form method="post" onsubmit="return confirm('Delete this upcoming academic session?');">
<input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="year" value="{{row.start_year}}">
<button class="delete" name="action" value="delete">Delete</button></form>
{% else %}<span class="locked">Locked</span>{% endif %}</td></tr>{% endfor %}
</tbody></table></div><p>Activation is locked until parent payments, promotion reconciliation and all session-dependent modules are ready. Copy settings before opening the new session fee masters to avoid default records taking precedence.</p></main></body></html>
"""
