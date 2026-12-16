"""Shared admission category and school-level bus master rules."""

ADMISSION_CATEGORIES = ("GEN", "OBC", "SC", "ST", "EWS", "STAFF", "AREA")
TRANSPORT_HEAD = "transport_fee"


def is_ews(category):
    return str(category or "").strip().upper() == "EWS"


def category_amount(category, head_code, amount):
    """EWS waives every non-transport fee, not just a fixed list of heads."""
    return 0 if is_ews(category) and head_code != TRANSPORT_HEAD else amount


def normalize_bus(value):
    value = " ".join(str(value or "").split()).upper()
    if len(value) > 80:
        raise ValueError("Bus number must be at most 80 characters.")
    return value


def bus_master_list(db, school_id):
    return [
        row["bus_number"]
        for row in db.transport_buses.find({"school_id": school_id}, {"bus_number": 1}).sort("bus_number", 1)
    ]


def add_bus(db, school_id, value):
    bus = normalize_bus(value)
    if not bus:
        raise ValueError("Enter a bus number.")
    col = db.transport_buses
    col.create_index([("school_id", 1), ("bus_key", 1)], unique=True)
    result = col.update_one(
        {"school_id": school_id, "bus_key": bus.casefold()},
        {"$setOnInsert": {"school_id": school_id, "bus_key": bus.casefold(), "bus_number": bus}},
        upsert=True,
    )
    if result.upserted_id is None:
        raise ValueError("Bus number already exists.")
    return bus


def validate_bus(db, school_id, selected, previous=""):
    selected = str(selected or "").strip()
    if not selected or selected == previous:
        return selected
    bus = normalize_bus(selected)
    row = db.transport_buses.find_one({"school_id": school_id, "bus_key": bus.casefold()})
    if not row:
        raise ValueError("Select a bus number from Transport Master.")
    return row["bus_number"]
