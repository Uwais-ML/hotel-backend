"""Comprehensive multi-tenant isolation, DB constraint, rate-limit, migration, and route-coverage tests."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from backend.app import app
from backend.rate_limit import (
    SlidingWindowLimiter,
    ceo_login_limiter,
    employee_login_limiter,
    register_limiter,
)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register_and_login(client, biz_name: str, ceo_name: str, password: str = "Pass1234"):
    reg = client.post(
        "/ceos/register",
        json={"business_name": biz_name, "name": ceo_name, "password": password},
    )
    assert reg.status_code == 201, reg.text
    reg_data = reg.json()
    assert "business_token" not in reg_data
    assert reg_data["business_id"] is not None

    login = client.post(
        "/auth/ceo/login",
        json={"name": ceo_name, "password": password},
    )
    assert login.status_code == 200, login.text
    login_data = login.json()
    assert "business_token" not in login_data
    assert login_data["business_id"] == reg_data["business_id"]
    return reg_data, login_data["access_token"]


def _seed_business(client, suffix: str):
    """Create a complete business with every entity type."""
    biz, ceo_token = _register_and_login(client, f"Biz {suffix}", f"ceo_{suffix}")
    h = _auth(ceo_token)

    co_ceo = client.post(
        "/ceos",
        json={"name": f"co_ceo_{suffix}", "password": "Pass1234"},
        headers=h,
    )
    assert co_ceo.status_code == 201, co_ceo.text

    br = client.post(
        "/branches",
        json={"location": f"Branch {suffix}", "normal_rooms_available": 5, "deluxe_rooms_available": 2},
        headers=h,
    )
    assert br.status_code == 201, br.text
    branch_id = br.json()["id"]

    emp = client.post(
        "/employees",
        json={
            "name": f"Emp {suffix}",
            "email": f"emp_{suffix}@example.com",
            "password": "Pass1234",
            "role": "manager",
            "branch_id": branch_id,
            "permissions": [
                "GET /branches",
                "GET /rooms",
                "GET /bookings",
                "POST /bookings",
                "GET /customers",
                "GET /stays",
                "GET /resources",
                "GET /tickets",
                "POST /tickets",
                "GET /tasks",
                "POST /tasks/{task_id}/forward",
                "POST /tasks/{task_id}/submit",
                "GET /notifications",
                "POST /rooms/{room_id}/lock",
                "POST /rooms/{room_id}/unlock",
                "GET /rooms/{room_id}/locks",
            ],
        },
        headers=h,
    )
    assert emp.status_code == 201, emp.text
    emp_id = emp.json()["id"]

    # Assign branch manager so resource refill requests work
    patch_br = client.patch(f"/branches/{branch_id}", json={"manager_id": emp_id}, headers=h)
    assert patch_br.status_code == 200, patch_br.text

    emp_login = client.post(
        "/auth/employee/login",
        json={"email": f"emp_{suffix}@example.com", "password": "Pass1234"},
    )
    assert emp_login.status_code == 200, emp_login.text
    emp_token = emp_login.json()["access_token"]
    assert "business_token" not in emp_login.json()

    cat = client.post(
        f"/branches/{branch_id}/room-categories",
        json={"name": f"Deluxe-{suffix}", "description": "Nice room"},
        headers=h,
    )
    assert cat.status_code == 201, cat.text
    cat_id = cat.json()["id"]

    fl = client.post(
        "/floors",
        json={"branch_id": branch_id, "floor_number": 1, "name": "Floor 1"},
        headers=h,
    )
    assert fl.status_code == 201, fl.text
    floor_id = fl.json()["id"]

    rm = client.post(
        "/rooms",
        json={"branch_id": branch_id, "floor_id": floor_id, "room_number": "101", "room_type": f"Deluxe-{suffix}"},
        headers=h,
    )
    assert rm.status_code == 201, rm.text
    room_id = rm.json()["id"]

    res = client.post(
        "/resources",
        json={"branch_id": branch_id, "name": "Soap", "quantity": 10, "unit": "bars"},
        headers=h,
    )
    assert res.status_code == 201, res.text
    resource_id = res.json()["id"]

    today = date.today()
    tomorrow = today + timedelta(days=1)
    bk = client.post(
        "/bookings",
        json={
            "branch_id": branch_id,
            "check_in_date": today.isoformat(),
            "check_out_date": tomorrow.isoformat(),
            "room_ids": [room_id],
            "guests": [
                {
                    "name": f"Guest {suffix}",
                    "phone_number": "9876543210",
                    "aadhaar_number": "123456789012",
                }
            ],
        },
        headers=h,
    )
    assert bk.status_code == 201, bk.text
    booking_id = bk.json()["id"]
    stay_id = bk.json()["stays"][0]["id"]
    customer_id = bk.json()["guests"][0]["id"]

    # Lock room 2nd room so booking above succeeded first
    rm2 = client.post(
        "/rooms",
        json={"branch_id": branch_id, "floor_id": floor_id, "room_number": "102", "room_type": f"Deluxe-{suffix}"},
        headers=h,
    )
    assert rm2.status_code == 201, rm2.text
    room2_id = rm2.json()["id"]

    lock = client.post(f"/rooms/{room2_id}/lock", json={"reason": "Maintenance"}, headers=h)
    assert lock.status_code == 201, lock.text

    # Task + Notification (created automatically for employee)
    task = client.post(
        "/tasks",
        json={"title": f"Task {suffix}", "assignee_id": emp_id, "timer_minutes": 15},
        headers=h,
    )
    assert task.status_code == 201, task.text
    task_id = task.json()["id"]

    notifs = client.get("/notifications", headers=_auth(emp_token))
    assert notifs.status_code == 200 and len(notifs.json()) >= 1
    notif_id = notifs.json()[0]["id"]

    # Ticket raised by employee
    tk = client.post(
        "/tickets",
        json={
            "action": "POST /bookings",
            "payload": {
                "branch_id": branch_id,
                "check_in_date": (today + timedelta(days=5)).isoformat(),
                "check_out_date": (today + timedelta(days=6)).isoformat(),
                "room_ids": [room_id],
                "guests": [
                    {
                        "name": f"TGuest {suffix}",
                        "phone_number": "9998887776",
                        "aadhaar_number": "987654321098",
                    }
                ],
            },
            "reason": "Need approval",
        },
        headers=_auth(emp_token),
    )
    assert tk.status_code == 201, tk.text
    ticket_id = tk.json()["id"]

    return {
        "business_id": biz["business_id"],
        "ceo_token": ceo_token,
        "co_ceo_id": co_ceo.json()["id"],
        "emp_token": emp_token,
        "emp_id": emp_id,
        "branch_id": branch_id,
        "cat_id": cat_id,
        "floor_id": floor_id,
        "room_id": room_id,
        "room2_id": room2_id,
        "resource_id": resource_id,
        "booking_id": booking_id,
        "customer_id": customer_id,
        "stay_id": stay_id,
        "task_id": task_id,
        "notif_id": notif_id,
        "ticket_id": ticket_id,
    }


def test_cross_tenant_isolation_every_resource(client, db_engine):
    a = _seed_business(client, "alpha")
    b = _seed_business(client, "beta")
    assert a["business_id"] != b["business_id"]

    ha = _auth(a["ceo_token"])
    ea = _auth(a["emp_token"])

    # CEOs list only shows Business A's CEOs
    ceos_a = client.get("/ceos", headers=ha).json()
    ceo_names_a = {c["name"] for c in ceos_a}
    assert "ceo_alpha" in ceo_names_a and "co_ceo_alpha" in ceo_names_a
    assert "ceo_beta" not in ceo_names_a and "co_ceo_beta" not in ceo_names_a

    # Branches: list, get, patch, delete, layout, room-categories
    assert all(x["id"] != b["branch_id"] for x in client.get("/branches", headers=ha).json())
    assert client.get(f"/branches/{b['branch_id']}", headers=ha).status_code == 404
    assert client.patch(f"/branches/{b['branch_id']}", json={"location": "Hacked"}, headers=ha).status_code == 404
    assert client.delete(f"/branches/{b['branch_id']}", headers=ha).status_code == 404
    assert client.get(f"/branches/{b['branch_id']}/layout", headers=ha).status_code == 404
    assert client.get(f"/branches/{b['branch_id']}/room-categories", headers=ha).status_code == 404
    assert client.post(f"/branches/{b['branch_id']}/room-categories", json={"name": "Evil"}, headers=ha).status_code == 404

    # Employees: list, get, patch, delete, cross-tenant create
    assert all(x["id"] != b["emp_id"] for x in client.get("/employees", headers=ha).json())
    assert client.get(f"/employees/{b['emp_id']}", headers=ha).status_code == 404
    assert client.patch(f"/employees/{b['emp_id']}", json={"salary": 1}, headers=ha).status_code == 404
    assert client.delete(f"/employees/{b['emp_id']}", headers=ha).status_code == 404
    assert client.post(
        "/employees",
        json={"name": "X", "email": "x@example.com", "password": "Pass1234", "role": "staff", "branch_id": b["branch_id"]},
        headers=ha,
    ).status_code == 404
    assert client.patch(f"/branches/{a['branch_id']}", json={"manager_id": b["emp_id"]}, headers=ha).status_code == 404

    # Room categories, floors, rooms, room history, bulk rooms, availability
    assert client.patch(f"/room-categories/{b['cat_id']}", json={"name": "Evil"}, headers=ha).status_code == 404
    assert client.delete(f"/room-categories/{b['cat_id']}", headers=ha).status_code == 404
    assert all(x["id"] != b["floor_id"] for x in client.get("/floors", headers=ha).json())
    assert client.post("/floors", json={"branch_id": b["branch_id"], "floor_number": 9}, headers=ha).status_code == 404
    assert client.patch(f"/floors/{b['floor_id']}", json={"name": "Evil"}, headers=ha).status_code == 404
    assert client.delete(f"/floors/{b['floor_id']}", headers=ha).status_code == 404
    assert all(x["id"] != b["room_id"] for x in client.get("/rooms", headers=ha).json())
    assert client.get(f"/rooms/{b['room_id']}", headers=ha).status_code == 404
    assert client.get(f"/rooms/{b['room_id']}/history", headers=ha).status_code == 404
    assert client.patch(f"/rooms/{b['room_id']}", json={"room_number": "999"}, headers=ha).status_code == 404
    assert client.delete(f"/rooms/{b['room_id']}", headers=ha).status_code == 404
    assert client.post("/rooms", json={"branch_id": b["branch_id"], "floor_id": b["floor_id"], "room_number": "999"}, headers=ha).status_code == 404
    assert client.post("/rooms/bulk", json={"floor_id": b["floor_id"], "room_number": "500", "count": 2}, headers=ha).status_code == 404
    today = date.today()
    assert client.get(
        f"/availability?branch_id={b['branch_id']}&check_in_date={today}&check_out_date={today + timedelta(days=1)}",
        headers=ha,
    ).status_code == 404

    # Locks
    assert client.get(f"/rooms/{b['room2_id']}/locks", headers=ha).status_code == 404
    assert client.post(f"/rooms/{b['room2_id']}/lock", json={"reason": "Evil"}, headers=ha).status_code == 404
    assert client.post(f"/rooms/{b['room2_id']}/unlock", json={"note": "Evil"}, headers=ha).status_code == 404

    # Resources
    assert all(x["id"] != b["resource_id"] for x in client.get("/resources", headers=ha).json())
    assert client.get(f"/resources/{b['resource_id']}", headers=ha).status_code == 404
    assert client.patch(f"/resources/{b['resource_id']}", json={"quantity": 999}, headers=ha).status_code == 404
    assert client.delete(f"/resources/{b['resource_id']}", headers=ha).status_code == 404
    assert client.post(f"/resources/{b['resource_id']}/request", json={"quantity": 50}, headers=ha).status_code == 404
    assert client.post("/resources", json={"branch_id": b["branch_id"], "name": "Evil", "quantity": 1}, headers=ha).status_code == 404

    # Bookings, Customers, Stays
    assert all(x["id"] != b["booking_id"] for x in client.get("/bookings", headers=ha).json())
    assert client.get(f"/bookings/{b['booking_id']}", headers=ha).status_code == 404
    assert client.delete(f"/bookings/{b['booking_id']}", headers=ha).status_code == 404
    assert all(x["id"] != b["customer_id"] for x in client.get("/customers", headers=ha).json())
    assert client.get(f"/customers/{b['customer_id']}", headers=ha).status_code == 404
    assert client.patch(f"/customers/{b['customer_id']}", json={"name": "Evil"}, headers=ha).status_code == 404
    assert client.patch(f"/customers/{b['customer_id']}/review", json={"review": "Bad"}, headers=ha).status_code == 404
    assert client.delete(f"/customers/{b['customer_id']}", headers=ha).status_code == 404
    assert all(x["id"] != b["stay_id"] for x in client.get("/stays", headers=ha).json())
    assert client.get(f"/stays/{b['stay_id']}", headers=ha).status_code == 404
    assert client.patch(f"/stays/{b['stay_id']}", json={"notes": "Evil"}, headers=ha).status_code == 404
    assert client.delete(f"/stays/{b['stay_id']}", headers=ha).status_code == 404
    assert client.post(f"/stays/{b['stay_id']}/check-in", headers=ha).status_code == 404
    assert client.post(f"/stays/{b['stay_id']}/check-out", headers=ha).status_code == 404
    assert client.post(
        "/stays",
        json={
            "customer_id": b["customer_id"],
            "branch_id": b["branch_id"],
            "check_in_date": today.isoformat(),
            "check_out_date": (today + timedelta(days=1)).isoformat(),
        },
        headers=ha,
    ).status_code == 404

    # Tickets
    assert all(x["id"] != b["ticket_id"] for x in client.get("/tickets", headers=ha).json())
    assert client.get(f"/tickets/{b['ticket_id']}", headers=ha).status_code == 404
    assert client.post(f"/tickets/{b['ticket_id']}/accept", json={}, headers=ha).status_code == 404
    assert client.post(f"/tickets/{b['ticket_id']}/decline", json={}, headers=ha).status_code == 404

    # Tasks & Notifications
    assert all(x["id"] != b["task_id"] for x in client.get("/tasks", headers=ha).json())
    assert client.get(f"/tasks/{b['task_id']}", headers=ha).status_code == 404
    assert client.post("/tasks", json={"title": "Evil", "assignee_id": b["emp_id"]}, headers=ha).status_code == 404
    assert client.post(f"/tasks/{b['task_id']}/forward", json={"employee_id": a["emp_id"]}, headers=ea).status_code == 404
    assert client.post(f"/tasks/{b['task_id']}/timer", json={"minutes": 5}, headers=ha).status_code == 404
    assert client.post(f"/tasks/{b['task_id']}/submit", json={"summary": "Evil"}, headers=ea).status_code == 404
    assert client.post(f"/tasks/{b['task_id']}/approve", json={}, headers=ha).status_code == 404
    assert client.post(f"/tasks/{b['task_id']}/reject", json={}, headers=ha).status_code == 404
    assert all(x["id"] != b["notif_id"] for x in client.get("/notifications", headers=ea).json())
    assert client.post(f"/notifications/{b['notif_id']}/read", headers=ea).status_code == 404

    # Billing, Payment Links & WhatsApp CRM isolation
    hb = _auth(b["ceo_token"])
    assert client.get(f"/billing/bookings/{b['booking_id']}/preview", headers=ha).status_code == 404
    assert client.get(f"/exports/csv?branch_id={b['branch_id']}", headers=ha).status_code == 404
    inv_b = client.post("/billing/invoices", json={"booking_id": b["booking_id"]}, headers=hb).json()
    assert all(x["id"] != inv_b["id"] for x in client.get("/billing/invoices", headers=ha).json())
    assert client.post("/billing/invoices", json={"booking_id": b["booking_id"]}, headers=ha).status_code == 404
    pl_b = client.post("/payment-links", json={"booking_id": b["booking_id"]}, headers=hb).json()
    assert all(x["id"] != pl_b["id"] for x in client.get("/payment-links", headers=ha).json())
    assert client.post("/payment-links", json={"booking_id": b["booking_id"]}, headers=ha).status_code == 404
    client.post("/whatsapp/embedded-signup", json={"waba_id": "w_b", "phone_number_id": "p_b"}, headers=hb)
    tpl_b = client.post("/whatsapp/templates", json={"name": "b_tpl", "body": "Hi"}, headers=hb).json()
    assert all(x["id"] != tpl_b["id"] for x in client.get("/whatsapp/templates", headers=ha).json())
    assert client.post(f"/whatsapp/templates/{tpl_b['id']}/approve", headers=ha).status_code == 404
    msg_b = client.post("/whatsapp/send", json={"customer_phone": "9998887776", "message_text": "Hello B"}, headers=hb).json()
    assert all(x["id"] != msg_b["id"] for x in client.get("/whatsapp/messages", headers=ha).json())
    assert client.post(f"/whatsapp/messages/{msg_b['id']}/verify", json={"verification_status": "verified"}, headers=ha).status_code == 404

    # Audit log rows carry business_id matching their branch
    with db_engine.connect() as conn:
        mismatches = conn.execute(
            text(
                """
                SELECT a.id FROM audit_log a
                JOIN branches br ON a.branch_id = br.id
                WHERE a.business_id <> br.business_id
                """
            )
        ).fetchall()
        assert mismatches == []


def test_per_business_uniqueness_and_db_constraints(client, db_engine):
    _, token_a = _register_and_login(client, "Uniq A", "ceo_ua")
    _, token_b = _register_and_login(client, "Uniq B", "ceo_ub")
    ha, hb = _auth(token_a), _auth(token_b)

    ba = client.post("/branches", json={"location": "A1"}, headers=ha).json()["id"]
    bb = client.post("/branches", json={"location": "B1"}, headers=hb).json()["id"]

    # Same customers.booking_id allowed across DIFFERENT businesses
    c1 = client.post(
        "/customers",
        json={"name": "Same", "booking_id": "SHARED-001", "aadhaar_number": "123456789012", "phone_number": "9000000001", "branch_id": ba},
        headers=ha,
    )
    c2 = client.post(
        "/customers",
        json={"name": "Same", "booking_id": "SHARED-001", "aadhaar_number": "123456789012", "phone_number": "9000000001", "branch_id": bb},
        headers=hb,
    )
    assert c1.status_code == 201 and c2.status_code == 201

    # Duplicate inside SAME business rejected with 409
    c3 = client.post(
        "/customers",
        json={"name": "Dup", "booking_id": "SHARED-001", "aadhaar_number": "123456789012", "phone_number": "9000000002", "branch_id": ba},
        headers=ha,
    )
    assert c3.status_code == 409

    # DB-level ON DELETE RESTRICT prevents deleting a business row with data
    biz_a_id = client.get("/auth/me", headers=ha).json()["business_id"]
    biz_b_id = client.get("/auth/me", headers=hb).json()["business_id"]
    with pytest.raises(IntegrityError):
        with db_engine.begin() as conn:
            conn.execute(text("DELETE FROM businesses WHERE id = :id"), {"id": biz_a_id})

    # DB-level composite FK prevents inserting child row with mismatched business_id
    with pytest.raises(IntegrityError):
        with db_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO floors (business_id, branch_id, floor_number, name) "
                    "VALUES (:biz, :br, 99, 'Mismatch')"
                ),
                {"biz": biz_b_id, "br": ba},
            )


def test_rate_limiting_auth_endpoints():
    limiter = SlidingWindowLimiter(max_requests=2, window_seconds=60)
    limiter.check("1.2.3.4")
    limiter.check("1.2.3.4")
    with pytest.raises(Exception) as exc_info:
        limiter.check("1.2.3.4")
    assert getattr(exc_info.value, "status_code", None) == 429
    # Different IP is unaffected
    limiter.check("5.6.7.8")


def test_migration_script_dry_run_stops_on_orphans(tmp_path):
    from sqlalchemy import create_engine as ce

    # Use a separate temporary schema inside the TEST database to test migration safety
    import os
    test_url = os.environ["TEST_DATABASE_URL"]
    base_engine = ce(test_url, future=True)
    with base_engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS mig_test CASCADE"))
        conn.execute(text("CREATE SCHEMA mig_test"))

    sep = "&" if "?" in test_url else "?"
    mig_url = f"{test_url}{sep}options=-csearch_path%3Dmig_test"
    mig_engine = ce(mig_url, future=True)
    with mig_engine.begin() as conn:
        conn.execute(text("CREATE TABLE ceos (id SERIAL PRIMARY KEY, name VARCHAR(120) UNIQUE NOT NULL, password TEXT NOT NULL)"))
        conn.execute(text("CREATE TABLE branches (id SERIAL PRIMARY KEY, location VARCHAR(255) NOT NULL, manager_id INTEGER, normal_rooms_available INTEGER NOT NULL DEFAULT 0, deluxe_rooms_available INTEGER NOT NULL DEFAULT 0, timezone VARCHAR(60) NOT NULL DEFAULT 'UTC')"))
        conn.execute(text("CREATE TABLE employees (id SERIAL PRIMARY KEY, name VARCHAR(120) NOT NULL, email VARCHAR(255) UNIQUE NOT NULL, password TEXT NOT NULL, role VARCHAR(50) NOT NULL, salary INTEGER NOT NULL DEFAULT 0, branch_id INTEGER NOT NULL REFERENCES branches(id), manager_id INTEGER, permissions JSONB NOT NULL DEFAULT '[]'::jsonb)"))
        for tbl in ("room_categories", "floors", "rooms", "bookings", "customers", "stays", "tickets", "tasks", "room_locks", "resources", "audit_log"):
            conn.execute(text(f"CREATE TABLE {tbl} (id SERIAL PRIMARY KEY, branch_id INTEGER REFERENCES branches(id))"))
        conn.execute(text("CREATE TABLE notifications (id SERIAL PRIMARY KEY, user_type VARCHAR(20), user_id INTEGER, task_id INTEGER)"))
        conn.execute(text("ALTER TABLE bookings ADD COLUMN code VARCHAR(40) UNIQUE"))
        conn.execute(text("ALTER TABLE customers ADD COLUMN booking_id VARCHAR(60) UNIQUE"))
        conn.execute(text("INSERT INTO ceos (name, password) VALUES ('CoCeo1', 'h1'), ('CoCeo2', 'h2')"))
        conn.execute(text("INSERT INTO branches (location) VALUES ('Main Branch')"))

    script = Path(__file__).resolve().parent.parent / "scripts" / "migrate_multi_tenant.py"
    dry = subprocess.run(
        [sys.executable, str(script), "--dry-run", "--database-url", mig_url],
        capture_output=True,
        text=True,
    )
    assert dry.returncode == 1, f"Expected non-zero exit on orphan rows, got {dry.returncode}: {dry.stdout} {dry.stderr}"
    assert "CoCeo1" in dry.stdout and "CoCeo2" in dry.stdout and "Main Branch" in dry.stdout

    # Now apply with explicit approved mapping keeping BOTH co-CEOs together
    mapping = {
        "businesses_to_create": [{"ref": "grp1", "name": "Group One Hotels"}],
        "ceos": {"1": {"business_ref": "grp1"}, "2": {"business_ref": "grp1"}},
        "branches": {"1": {"business_ref": "grp1"}},
        "notifications": {},
        "audit_log_null_branch": {},
    }
    map_file = tmp_path / "mapping.json"
    map_file.write_text(json.dumps(mapping))

    app_run = subprocess.run(
        [sys.executable, str(script), "--apply", "--mapping", str(map_file), "--database-url", mig_url],
        capture_output=True,
        text=True,
    )
    assert app_run.returncode == 0, f"Apply failed: {app_run.stdout} {app_run.stderr}"

    with mig_engine.connect() as conn:
        biz_ids = conn.execute(text("SELECT DISTINCT business_id FROM ceos")).scalars().all()
        assert len(biz_ids) == 1, "Co-CEOs must stay in the same business!"
        br_biz = conn.execute(text("SELECT business_id FROM branches WHERE id = 1")).scalar_one()
        assert br_biz == biz_ids[0]

    with base_engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS mig_test CASCADE"))
    mig_engine.dispose()
    base_engine.dispose()


# Every non-public API route MUST be explicitly registered here with tenant isolation coverage.
PUBLIC_ROUTES = {
    ("GET", "/"),
    ("GET", "/health"),
    ("POST", "/ceos/register"),
    ("POST", "/auth/ceo/login"),
    ("POST", "/auth/employee/login"),
    ("GET", "/pay/{token}"),
    ("POST", "/pay/{token}/complete"),
    ("GET", "/webhooks/whatsapp/{business_id}"),
    ("POST", "/webhooks/whatsapp/{business_id}"),
}

TENANT_COVERED_ROUTES = {
    ("GET", "/auth/me"),
    ("GET", "/permission-options"),
    ("GET", "/ceos"),
    ("POST", "/ceos"),
    ("GET", "/branches"),
    ("POST", "/branches"),
    ("GET", "/branches/{branch_id}"),
    ("PATCH", "/branches/{branch_id}"),
    ("DELETE", "/branches/{branch_id}"),
    ("GET", "/branches/{branch_id}/layout"),
    ("GET", "/branches/{branch_id}/room-categories"),
    ("POST", "/branches/{branch_id}/room-categories"),
    ("PATCH", "/room-categories/{category_id}"),
    ("DELETE", "/room-categories/{category_id}"),
    ("GET", "/employees"),
    ("POST", "/employees"),
    ("GET", "/employees/{employee_id}"),
    ("PATCH", "/employees/{employee_id}"),
    ("DELETE", "/employees/{employee_id}"),
    ("GET", "/floors"),
    ("POST", "/floors"),
    ("PATCH", "/floors/{floor_id}"),
    ("DELETE", "/floors/{floor_id}"),
    ("GET", "/rooms"),
    ("POST", "/rooms"),
    ("POST", "/rooms/bulk"),
    ("GET", "/rooms/{room_id}"),
    ("PATCH", "/rooms/{room_id}"),
    ("DELETE", "/rooms/{room_id}"),
    ("GET", "/rooms/{room_id}/history"),
    ("GET", "/rooms/{room_id}/locks"),
    ("POST", "/rooms/{room_id}/lock"),
    ("POST", "/rooms/{room_id}/unlock"),
    ("GET", "/availability"),
    ("GET", "/resources"),
    ("POST", "/resources"),
    ("GET", "/resources/{resource_id}"),
    ("PATCH", "/resources/{resource_id}"),
    ("DELETE", "/resources/{resource_id}"),
    ("POST", "/resources/{resource_id}/request"),
    ("POST", "/bookings/extract-aadhaar"),
    ("GET", "/bookings"),
    ("POST", "/bookings"),
    ("GET", "/bookings/{booking_id}"),
    ("DELETE", "/bookings/{booking_id}"),
    ("GET", "/customers"),
    ("POST", "/customers"),
    ("GET", "/customers/{customer_id}"),
    ("PATCH", "/customers/{customer_id}"),
    ("PATCH", "/customers/{customer_id}/review"),
    ("DELETE", "/customers/{customer_id}"),
    ("GET", "/stays"),
    ("POST", "/stays"),
    ("GET", "/stays/{stay_id}"),
    ("PATCH", "/stays/{stay_id}"),
    ("DELETE", "/stays/{stay_id}"),
    ("POST", "/stays/{stay_id}/check-in"),
    ("POST", "/stays/{stay_id}/check-out"),
    ("GET", "/tickets"),
    ("POST", "/tickets"),
    ("GET", "/tickets/{ticket_id}"),
    ("POST", "/tickets/{ticket_id}/accept"),
    ("POST", "/tickets/{ticket_id}/decline"),
    ("GET", "/tasks"),
    ("POST", "/tasks"),
    ("GET", "/tasks/{task_id}"),
    ("POST", "/tasks/{task_id}/forward"),
    ("POST", "/tasks/{task_id}/timer"),
    ("POST", "/tasks/{task_id}/submit"),
    ("POST", "/tasks/{task_id}/approve"),
    ("POST", "/tasks/{task_id}/reject"),
    ("GET", "/notifications"),
    ("POST", "/notifications/{notification_id}/read"),
    ("GET", "/billing/settings"),
    ("POST", "/billing/settings"),
    ("GET", "/billing/invoices"),
    ("POST", "/billing/invoices"),
    ("GET", "/billing/bookings/{booking_id}/preview"),
    ("GET", "/payment-links"),
    ("POST", "/payment-links"),
    ("GET", "/exports/csv"),
    ("GET", "/whatsapp/config"),
    ("POST", "/whatsapp/embedded-signup"),
    ("GET", "/whatsapp/templates"),
    ("POST", "/whatsapp/templates"),
    ("POST", "/whatsapp/templates/{template_id}/approve"),
    ("GET", "/whatsapp/messages"),
    ("POST", "/whatsapp/send"),
    ("POST", "/whatsapp/messages/{message_id}/verify"),
    ("GET", "/ai/usage"),
    ("POST", "/ai/documents"),
    ("POST", "/ai/chat"),
    ("POST", "/ai/chat/stream"),
}


def test_all_routes_have_tenant_isolation_coverage():
    """Fails automatically if a new API route is added without tenant isolation coverage."""
    skip_prefixes = ("/openapi", "/docs", "/redoc", "/ui")
    discovered: set[tuple[str, str]] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        if route.path.startswith(skip_prefixes):
            continue
        for method in route.methods - {"HEAD", "OPTIONS"}:
            discovered.add((method, route.path))

    uncovered = sorted(discovered - PUBLIC_ROUTES - TENANT_COVERED_ROUTES)
    assert not uncovered, (
        "Routes missing tenant isolation coverage (add scoping + tests + registry entry): "
        f"{uncovered}"
    )
