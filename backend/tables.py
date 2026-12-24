"""SQLAlchemy table objects built from db/db.schema.json."""

from __future__ import annotations

from db.database import build_metadata

metadata, TABLES = build_metadata()

ceos = TABLES["ceos"]
branches = TABLES["branches"]
employees = TABLES["employees"]
tickets = TABLES["tickets"]
customers = TABLES["customers"]
stays = TABLES["stays"]
room_categories = TABLES["room_categories"]
floors = TABLES["floors"]
rooms = TABLES["rooms"]
bookings = TABLES["bookings"]
tasks = TABLES["tasks"]
notifications = TABLES["notifications"]
room_locks = TABLES["room_locks"]
resources = TABLES["resources"]
audit_log = TABLES["audit_log"]
