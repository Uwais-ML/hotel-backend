"""Task workflow: views, notifications and approved-only changes."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from backend.helpers import (
    _get_branch,
    _get_ceo,
    _get_employee,
    _get_resource,
    _is_ceo,
    _is_subset,
    _one,
    _require_business_id,
    _utcnow,
    _validate_model,
)
from backend.models import (
    BranchChange,
    BranchUpdate,
    EmployeeChange,
    EmployeeUpdate,
    ResourceChange,
    SalaryChange,
)
from backend.security import hash_password
from backend.tables import branches, employees, notifications, resources, tasks
from db.database import endpoint_matches, get_connection

TASK_STATUSES = ("assigned", "in_progress", "submitted", "approved", "rejected")
TASK_CHANGE_ACTIONS = (
    "update_salary",
    "update_employee",
    "update_branch",
    "update_resource",
)
TASK_ASSIGNEE_BASE_PERMISSIONS = (
    "GET /tasks",
    "GET /tasks/{task_id}",
    "POST /tasks/{task_id}/submit",
    "POST /tasks/{task_id}/timer",
    "GET /notifications",
    "POST /notifications/{notification_id}/read",
)


def _ensure_task_assignee_permissions(conn, assignee: dict[str, Any]) -> None:
    """Ensure a task assignee has the basic permissions needed to view, time, and submit tasks."""
    current = list(assignee.get("permissions") or [])
    seen = set(current)
    added = [perm for perm in TASK_ASSIGNEE_BASE_PERMISSIONS if perm not in seen]
    if not added:
        return
    updated = current + added
    conn.execute(
        update(employees)
        .where(employees.c.id == assignee["id"])
        .values(permissions=updated)
    )
    assignee["permissions"] = updated


def _get_task(conn, task_id: int, business_id: int | None = None) -> dict[str, Any] | None:
    query = select(tasks).where(tasks.c.id == task_id)
    if business_id is not None:
        query = query.where(tasks.c.business_id == business_id)
    return _one(conn.execute(query))


def _task_history(task: dict[str, Any]) -> list[dict[str, Any]]:
    history = task.get("history")
    return list(history) if isinstance(history, list) else []


def _notify(
    conn,
    user_type: str,
    user_id: int | None,
    task_id: int | None,
    kind: str,
    message: str,
    business_id: int | None = None,
) -> None:
    if user_id is None:
        return
    if business_id is None and task_id is not None:
        trow = _get_task(conn, task_id)
        business_id = trow.get("business_id") if trow else None
    if business_id is None:
        return
    conn.execute(
        insert(notifications).values(
            business_id=business_id,
            user_type=user_type,
            user_id=user_id,
            task_id=task_id,
            kind=kind,
            message=message,
        )
    )


def _create_task(
    conn,
    user: dict[str, Any],
    title: str,
    description: str | None,
    assignee: dict[str, Any],
    timer_minutes: int | None = None,
) -> dict[str, Any]:
    """Store a CEO task for one employee and notify the assignee."""
    biz_id = _require_business_id(user)
    now = _utcnow()
    due_at = (
        now + timedelta(minutes=timer_minutes) if timer_minutes else None
    )
    history = [
        {
            "at": now.isoformat(),
            "action": "created",
            "by_type": "ceo",
            "by_id": user["id"],
            "by_name": user["name"],
            "to_id": assignee["id"],
            "to_name": assignee["name"],
            "note": None,
            "timer_minutes": timer_minutes,
        }
    ]
    row = _one(
        conn.execute(
            insert(tasks)
            .values(
                business_id=biz_id,
                title=title,
                description=description,
                branch_id=assignee["branch_id"],
                created_by=user["id"],
                assignee_id=assignee["id"],
                given_by_type="ceo",
                given_by_id=user["id"],
                status="assigned",
                timer_minutes=timer_minutes,
                timer_set_at=now if due_at else None,
                due_at=due_at,
                history=history,
                created_at=now,
                updated_at=now,
            )
            .returning(tasks)
        )
    )
    _ensure_task_assignee_permissions(conn, assignee)
    timer_text = f" Timer: {timer_minutes} minutes." if due_at else ""
    _notify(
        conn,
        "employee",
        assignee["id"],
        row["id"],
        "task_assigned",
        f"{user['name']} (CEO) gave you the task '{row['title']}'.{timer_text}",
        business_id=biz_id,
    )
    return row


def _is_task_assignee(task: dict[str, Any], user: dict[str, Any]) -> bool:
    return user.get("user_type") == "employee" and task["assignee_id"] == user["id"]


def _is_task_giver(task: dict[str, Any], user: dict[str, Any]) -> bool:
    if task["given_by_type"] == "ceo":
        return user.get("user_type") == "ceo" and task["given_by_id"] == user["id"]
    return user.get("user_type") == "employee" and task["given_by_id"] == user["id"]


def _can_forward_tasks(user: dict[str, Any]) -> bool:
    """True when the user may forward tasks (given by endpoint permission)."""
    if _is_ceo(user):
        return True
    return endpoint_matches(
        user.get("permissions") or [], "POST", "/tasks/{task_id}/forward"
    )


def _can_view_task(task: dict[str, Any], user: dict[str, Any]) -> bool:
    if _is_ceo(user):
        return True
    if user.get("branch_id") != task["branch_id"]:
        return False
    if _can_forward_tasks(user):
        return True
    return _is_task_assignee(task, user) or (
        task["given_by_type"] == "employee" and task["given_by_id"] == user["id"]
    )


def _task_view_for(conn, task: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    data = dict(task)
    data["change_payload"] = data.get("change_payload") or {}
    data["history"] = _task_history(data)

    assignee = _get_employee(conn, data["assignee_id"])
    data["assignee_name"] = assignee["name"] if assignee else None
    data["assignee_role"] = assignee["role"] if assignee else None

    branch = _get_branch(conn, data["branch_id"])
    data["branch_location"] = branch["location"] if branch else None

    if data["given_by_type"] == "ceo":
        giver = _get_ceo(conn, data["given_by_id"]) if data.get("given_by_id") else None
    else:
        giver = _get_employee(conn, data["given_by_id"]) if data.get("given_by_id") else None
    data["given_by_name"] = giver["name"] if giver else None

    creator = _get_ceo(conn, data["created_by"]) if data.get("created_by") else None
    data["created_by_name"] = creator["name"] if creator else None
    forwarder = (
        _get_employee(conn, data["forwarded_by"]) if data.get("forwarded_by") else None
    )
    data["forwarded_by_name"] = forwarder["name"] if forwarder else None

    now = _utcnow()
    due_at = data.get("due_at")
    open_status = data["status"] in ("assigned", "in_progress")
    data["overdue"] = bool(open_status and due_at is not None and due_at < now)
    if due_at is not None and open_status:
        data["remaining_seconds"] = int((due_at - now).total_seconds())
    else:
        data["remaining_seconds"] = None

    is_assignee = _is_task_assignee(data, user)
    is_giver = _is_task_giver(data, user)
    data["is_assignee"] = is_assignee
    data["is_giver"] = is_giver
    data["can_forward"] = is_assignee and _can_forward_tasks(user) and open_status
    data["can_set_timer"] = (is_assignee or is_giver) and open_status
    data["can_submit"] = is_assignee and data["status"] in (
        "assigned",
        "in_progress",
        "rejected",
    )
    data["can_review"] = is_giver and data["status"] == "submitted"
    return data


def _task_target_employee(conn, task: dict[str, Any], employee_id: Any) -> dict[str, Any]:
    if not isinstance(employee_id, int) or isinstance(employee_id, bool):
        raise HTTPException(status_code=422, detail="employee_id must be a number")
    employee = _get_employee(conn, employee_id, task.get("business_id"))
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found")
    if employee["branch_id"] != task["branch_id"]:
        raise HTTPException(
            status_code=403,
            detail="The change must be for an employee in the task's branch",
        )
    return employee


def _validate_task_change(
    conn, task: dict[str, Any], action: str, raw_payload: dict[str, Any] | None
) -> tuple[dict[str, Any], str]:
    """Validate a proposed change and return (stored payload, readable summary).

    Nothing is applied here. The change is stored on the task and applied only
    when the task giver approves it.
    """
    if action not in TASK_CHANGE_ACTIONS:
        raise HTTPException(status_code=400, detail=f"Unsupported change type: {action}")
    raw = dict(raw_payload or {})

    if action == "update_salary":
        model = _validate_model(SalaryChange, raw)
        employee = _task_target_employee(conn, task, model.employee_id)
        old_salary = employee.get("salary") or 0
        new_salary = model.new_salary
        if new_salary > old_salary:
            direction = f"increase of {new_salary - old_salary}"
        elif new_salary < old_salary:
            direction = f"decrease of {old_salary - new_salary}"
        else:
            direction = "no change"
        summary = (
            f"Salary of {employee['name']} (#{employee['id']}): {old_salary} to "
            f"{new_salary} ({direction})"
        )
        return {"employee_id": employee["id"], "new_salary": new_salary}, summary

    if action == "update_branch":
        model = _validate_model(BranchChange, raw)
        changes = dict(model.changes or {})
        changes.pop("reason", None)
        update_model = _validate_model(BranchUpdate, changes)
        data = update_model.model_dump(exclude_unset=True)
        if not data:
            raise HTTPException(status_code=422, detail="No changes given for the branch")
        branch = _get_branch(conn, task["branch_id"], task.get("business_id"))
        if branch is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        if data.get("manager_id") is not None:
            manager = _get_employee(conn, data["manager_id"], task.get("business_id"))
            if manager is None:
                raise HTTPException(status_code=404, detail="Manager employee not found")
            if manager["branch_id"] != branch["id"]:
                raise HTTPException(
                    status_code=403, detail="Manager must be an employee of the branch"
                )
        parts = []
        for key, new_value in data.items():
            old_value = branch.get(key)
            parts.append(f"{key.replace('_', ' ')}: {old_value} to {new_value}")
        summary = f"Branch {branch['location']} (#{branch['id']}): " + ", ".join(parts)
        return {"changes": data}, summary

    if action == "update_resource":
        model = _validate_model(ResourceChange, raw)
        resource = _get_resource(conn, model.resource_id, task.get("business_id"))
        if resource is None:
            raise HTTPException(status_code=404, detail="Resource not found")
        if resource["branch_id"] != task["branch_id"]:
            raise HTTPException(
                status_code=403,
                detail="The change must be for a resource in the task's branch",
            )
        unit = f" {resource['unit']}" if resource.get("unit") else ""
        old_quantity = resource.get("quantity") or 0
        summary = (
            f"Resource {resource['name']} (#{resource['id']}): "
            f"{old_quantity}{unit} to {model.quantity}{unit}"
        )
        return {"resource_id": resource["id"], "quantity": model.quantity}, summary

    # update_employee
    model = _validate_model(EmployeeChange, raw)
    employee = _task_target_employee(conn, task, model.employee_id)
    changes = dict(model.changes or {})
    changes.pop("reason", None)
    update_model = _validate_model(EmployeeUpdate, changes)
    data = update_model.model_dump(exclude_unset=True)
    for key in ("name", "email", "role", "salary", "password", "branch_id"):
        if key in data and data[key] is None:
            data.pop(key)
    if not data:
        raise HTTPException(status_code=422, detail="No changes given for the employee")
    if "branch_id" in data and data["branch_id"] != employee["branch_id"]:
        raise HTTPException(
            status_code=400, detail="This task cannot move an employee to another branch"
        )
    if task["given_by_type"] == "employee" and task.get("given_by_id"):
        giver_employee = _get_employee(conn, task["given_by_id"])
        giver_permissions = (
            (giver_employee.get("permissions") or []) if giver_employee else []
        )
    else:
        giver_permissions = ["*"]
    requested = (data["permissions"] or []) if "permissions" in data else None
    if requested is not None and not _is_subset(giver_permissions, requested):
        raise HTTPException(
            status_code=403,
            detail="The task giver cannot grant permissions they do not have",
        )
    if data.get("manager_id") is not None:
        if data["manager_id"] == employee["id"]:
            raise HTTPException(
                status_code=400, detail="An employee cannot be their own manager"
            )
        manager = _get_employee(conn, data["manager_id"], task.get("business_id"))
        if manager is None:
            raise HTTPException(status_code=404, detail="Manager employee not found")
        if manager["branch_id"] != task["branch_id"]:
            raise HTTPException(
                status_code=403, detail="Manager must be an employee of the branch"
            )
    if data.get("email") is not None:
        data["email"] = data["email"].strip().lower()
    if "password" in data:
        data["password"] = hash_password(data["password"])
    if "permissions" in data and data["permissions"] is None:
        data["permissions"] = []
    parts = []
    for key, value in data.items():
        if key == "password":
            parts.append("password changed")
        elif key == "permissions":
            parts.append("permissions changed")
        elif key in ("salary", "manager_id", "role", "name", "email", "branch_id"):
            parts.append(f"{key.replace('_', ' ')}: {employee.get(key)} to {value}")
        else:
            parts.append(f"{key.replace('_', ' ')} changed")
    summary = f"Employee {employee['name']} (#{employee['id']}): " + ", ".join(parts)
    return {"employee_id": employee["id"], "changes": data}, summary


def _apply_task_change(conn, task: dict[str, Any]) -> None:
    """Apply the change stored on an approved task. No-op for plain tasks."""
    action = task.get("change_action")
    if not action:
        return
    payload, _ = _validate_task_change(
        conn, task, action, dict(task.get("change_payload") or {})
    )
    if action == "update_salary":
        conn.execute(
            update(employees)
            .where(employees.c.id == payload["employee_id"])
            .values(salary=payload["new_salary"])
        )
    elif action == "update_branch":
        conn.execute(
            update(branches)
            .where(branches.c.id == task["branch_id"])
            .values(**payload["changes"])
        )
    elif action == "update_employee":
        conn.execute(
            update(employees)
            .where(employees.c.id == payload["employee_id"])
            .values(**payload["changes"])
        )
    elif action == "update_resource":
        conn.execute(
            update(resources)
            .where(resources.c.id == payload["resource_id"])
            .values(quantity=payload["quantity"], updated_at=_utcnow())
        )


def _task_actor(user: dict[str, Any]) -> tuple[str, int]:
    return ("ceo" if user.get("user_type") == "ceo" else "employee", user["id"])


def _review_task(
    task_id: int,
    payload: TaskReview | None,
    user: dict[str, Any],
    approve: bool,
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        task = _get_task(conn, task_id, biz_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if not _is_task_giver(task, user):
            raise HTTPException(
                status_code=403,
                detail="Only the person who gave this task can approve or reject the work",
            )
        if task["status"] != "submitted":
            raise HTTPException(
                status_code=409, detail="This task is not waiting for approval"
            )
        note = ((payload.note or "").strip() or None) if payload else None
        if approve and task.get("change_action"):
            try:
                _apply_task_change(conn, task)
            except IntegrityError:
                raise HTTPException(
                    status_code=409,
                    detail="The change could not be applied because the data conflicts with current records",
                )
            except HTTPException as exc:
                raise HTTPException(
                    status_code=409,
                    detail=f"The change could not be applied: {exc.detail}",
                )
        now = _utcnow()
        status = "approved" if approve else "rejected"
        history = _task_history(task) + [
            {
                "at": now.isoformat(),
                "action": status,
                "by_type": _task_actor(user)[0],
                "by_id": user["id"],
                "by_name": user["name"],
                "note": note,
            }
        ]
        row = _one(
            conn.execute(
                update(tasks)
                .where(tasks.c.id == task_id, tasks.c.business_id == biz_id)
                .values(
                    status=status,
                    reviewed_by_type=_task_actor(user)[0],
                    reviewed_by_id=user["id"],
                    review_note=note,
                    reviewed_at=now,
                    history=history,
                    updated_at=now,
                )
                .returning(tasks)
            )
        )
        title = task["title"]
        if approve:
            applied = " The change is now applied." if task.get("change_action") else ""
            message = f"{user['name']} approved your work on '{title}'.{applied}"
        else:
            message = (
                f"{user['name']} rejected your work on '{title}'. "
                "You can do the task again and submit new work."
            )
        if note:
            message += f" Note: {note}"
        _notify(
            conn,
            "employee",
            task["assignee_id"],
            task_id,
            "task_approved" if approve else "task_rejected",
            message,
        )
        if task.get("created_by") is not None and not (
            user.get("user_type") == "ceo" and user["id"] == task["created_by"]
        ):
            assignee = _get_employee(conn, task["assignee_id"])
            assignee_name = assignee["name"] if assignee else "the employee"
            decision = "approved" if approve else "rejected"
            if approve and task.get("change_summary"):
                decision += f" the change ({task['change_summary']})"
            _notify(
                conn,
                "ceo",
                task["created_by"],
                task_id,
                "task_approved" if approve else "task_rejected",
                f"{user['name']} {decision} for task '{title}' done by {assignee_name}.",
            )
        return _task_view_for(conn, row, user)
