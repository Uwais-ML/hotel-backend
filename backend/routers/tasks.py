"""Task endpoints: CEO to manager, manager to employee, then approval."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import and_, or_, select, update

from backend.deps import require_permission
from backend.helpers import (
    _all,
    _get_branch,
    _get_employee,
    _is_ceo,
    _one,
    _require_branch_access,
    _require_business_id,
    _require_ceo,
    _utcnow,
)
from backend.models import TaskCreate, TaskForward, TaskReview, TaskSubmit, TaskTimer
from backend.services.tasks import (
    TASK_STATUSES,
    _can_forward_tasks,
    _can_view_task,
    _create_task,
    _ensure_task_assignee_permissions,
    _get_task,
    _is_task_assignee,
    _is_task_giver,
    _notify,
    _review_task,
    _task_actor,
    _task_history,
    _task_view_for,
    _validate_task_change,
)
from backend.tables import tasks
from db.database import get_connection

router = APIRouter()


@router.post("/tasks", status_code=201)
def create_task(
    payload: TaskCreate, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    """A CEO gives a task to any employee. That employee can forward it to a colleague."""
    _require_ceo(user, "give tasks")
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        assignee = _get_employee(conn, payload.assignee_id, biz_id)
        if assignee is None:
            raise HTTPException(status_code=404, detail="Employee not found")
        branch = _get_branch(conn, assignee["branch_id"], biz_id)
        if branch is None:
            raise HTTPException(status_code=404, detail="Branch not found")
        row = _create_task(
            conn,
            user,
            title=payload.title,
            description=payload.description,
            assignee=assignee,
            timer_minutes=payload.timer_minutes,
        )
        return _task_view_for(conn, row, user)


@router.get("/tasks")
def list_tasks(
    status: str | None = None,
    branch_id: int | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> list[dict[str, Any]]:
    biz_id = _require_business_id(user)
    if status is not None and status not in TASK_STATUSES:
        raise HTTPException(
            status_code=400,
            detail="status must be assigned, in_progress, submitted, approved or rejected",
        )
    if branch_id is not None and not _is_ceo(user) and branch_id != user["branch_id"]:
        raise HTTPException(status_code=403, detail="You can only access your own branch")
    with get_connection() as conn:
        query = (
            select(tasks)
            .where(tasks.c.business_id == biz_id)
            .order_by(tasks.c.id.desc())
        )
        if not _is_ceo(user):
            query = query.where(tasks.c.branch_id == user["branch_id"])
            if not _can_forward_tasks(user):
                query = query.where(
                    or_(
                        tasks.c.assignee_id == user["id"],
                        and_(
                            tasks.c.given_by_type == "employee",
                            tasks.c.given_by_id == user["id"],
                        ),
                    )
                )
        elif branch_id is not None:
            query = query.where(tasks.c.branch_id == branch_id)
        if status is not None:
            query = query.where(tasks.c.status == status)
        rows = _all(conn.execute(query))
        return [_task_view_for(conn, row, user) for row in rows]


@router.get("/tasks/{task_id}")
def get_task(
    task_id: int, user: dict[str, Any] = Depends(require_permission)
) -> dict[str, Any]:
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        task = _get_task(conn, task_id, biz_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if not _can_view_task(task, user):
            raise HTTPException(status_code=403, detail="You cannot view this task")
        return _task_view_for(conn, task, user)


@router.post("/tasks/{task_id}/forward")
def forward_task(
    task_id: int,
    payload: TaskForward,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    """The assignee forwards the task to any employee in the same branch."""
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        task = _get_task(conn, task_id, biz_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        _require_branch_access(user, task["branch_id"])
        if not _is_task_assignee(task, user):
            raise HTTPException(
                status_code=403, detail="Only the person who has this task can forward it"
            )
        if task["status"] not in ("assigned", "in_progress"):
            raise HTTPException(
                status_code=409,
                detail=f"Task is {task['status']} and cannot be forwarded now",
            )
        target = _get_employee(conn, payload.employee_id, biz_id)
        if target is None:
            raise HTTPException(status_code=404, detail="Employee not found")
        if target["branch_id"] != task["branch_id"]:
            raise HTTPException(
                status_code=403,
                detail="You can only forward this task to an employee in your branch",
            )
        if target["id"] == user["id"]:
            raise HTTPException(
                status_code=400, detail="Choose another employee to forward the task to"
            )
        note = (payload.note or "").strip() or None
        now = _utcnow()
        history = _task_history(task) + [
            {
                "at": now.isoformat(),
                "action": "forwarded",
                "by_type": "employee",
                "by_id": user["id"],
                "by_name": user["name"],
                "to_id": target["id"],
                "to_name": target["name"],
                "note": note,
                "timer_minutes": payload.timer_minutes,
            }
        ]
        values: dict[str, Any] = {
            "assignee_id": target["id"],
            "forwarded_by": user["id"],
            "given_by_type": "employee",
            "given_by_id": user["id"],
            "status": "assigned",
            "started_at": None,
            "history": history,
            "updated_at": now,
        }
        if payload.timer_minutes is not None:
            values["timer_minutes"] = payload.timer_minutes
            values["timer_set_at"] = now
            values["due_at"] = now + timedelta(minutes=payload.timer_minutes)
        row = _one(
            conn.execute(
                update(tasks).where(tasks.c.id == task_id).values(**values).returning(tasks)
            )
        )
        _ensure_task_assignee_permissions(conn, target)
        message = f"{user['name']} forwarded the task '{task['title']}' to you."
        if note:
            message += f" Note: {note}"
        if payload.timer_minutes:
            message += f" Timer: {payload.timer_minutes} minutes."
        _notify(conn, "employee", target["id"], task_id, "task_forwarded", message)
        if task.get("created_by") is not None:
            _notify(
                conn,
                "ceo",
                task["created_by"],
                task_id,
                "task_forwarded",
                f"{user['name']} forwarded the task '{task['title']}' to {target['name']}.",
            )
        return _task_view_for(conn, row, user)


@router.post("/tasks/{task_id}/timer")
def set_task_timer(
    task_id: int,
    payload: TaskTimer,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    """Start or restart the timer on a task. The due time is now + minutes."""
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        task = _get_task(conn, task_id, biz_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        _require_branch_access(user, task["branch_id"])
        is_assignee = _is_task_assignee(task, user)
        is_giver = _is_task_giver(task, user)
        if not (is_assignee or is_giver):
            raise HTTPException(
                status_code=403,
                detail="Only the task assignee or the task giver can set the timer",
            )
        if task["status"] not in ("assigned", "in_progress"):
            raise HTTPException(
                status_code=409, detail=f"Task is {task['status']} and has no open timer"
            )
        now = _utcnow()
        due_at = now + timedelta(minutes=payload.minutes)
        values: dict[str, Any] = {
            "timer_minutes": payload.minutes,
            "timer_set_at": now,
            "due_at": due_at,
            "updated_at": now,
        }
        if task["status"] == "assigned":
            values["status"] = "in_progress"
            values["started_at"] = task.get("started_at") or now
        values["history"] = _task_history(task) + [
            {
                "at": now.isoformat(),
                "action": "timer",
                "by_type": _task_actor(user)[0],
                "by_id": user["id"],
                "by_name": user["name"],
                "timer_minutes": payload.minutes,
                "due_at": due_at.isoformat(),
            }
        ]
        row = _one(
            conn.execute(
                update(tasks).where(tasks.c.id == task_id).values(**values).returning(tasks)
            )
        )
        if is_assignee:
            _notify(
                conn,
                task["given_by_type"],
                task["given_by_id"],
                task_id,
                "task_timer",
                f"{user['name']} started the timer on '{task['title']}': {payload.minutes} minutes.",
            )
        else:
            _notify(
                conn,
                "employee",
                task["assignee_id"],
                task_id,
                "task_timer",
                f"{user['name']} set a timer of {payload.minutes} minutes on '{task['title']}'.",
            )
        return _task_view_for(conn, row, user)


@router.post("/tasks/{task_id}/submit")
def submit_task(
    task_id: int,
    payload: TaskSubmit,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    """The assignee reports the work. A proposed change waits for approval."""
    biz_id = _require_business_id(user)
    with get_connection() as conn:
        task = _get_task(conn, task_id, biz_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        _require_branch_access(user, task["branch_id"])
        if not _is_task_assignee(task, user):
            raise HTTPException(
                status_code=403, detail="Only the assigned employee can complete this task"
            )
        if task["status"] not in ("assigned", "in_progress", "rejected"):
            raise HTTPException(
                status_code=409,
                detail=f"Task is {task['status']} and cannot be submitted now",
            )
        action = payload.change_action
        raw_change = dict(payload.change_payload or {})
        if action is None:
            if raw_change:
                raise HTTPException(
                    status_code=422,
                    detail="Choose a change type before you send change fields",
                )
            change_payload: dict[str, Any] = {}
            change_summary = None
        else:
            change_payload, change_summary = _validate_task_change(
                conn, task, action, raw_change
            )
        now = _utcnow()
        history = _task_history(task) + [
            {
                "at": now.isoformat(),
                "action": "submitted",
                "by_type": "employee",
                "by_id": user["id"],
                "by_name": user["name"],
                "summary": payload.summary,
                "change_action": action,
                "change_summary": change_summary,
            }
        ]
        row = _one(
            conn.execute(
                update(tasks)
                .where(tasks.c.id == task_id)
                .values(
                    status="submitted",
                    started_at=task.get("started_at") or now,
                    submitted_at=now,
                    submission_summary=payload.summary,
                    change_action=action,
                    change_payload=change_payload,
                    change_summary=change_summary,
                    reviewed_by_type=None,
                    reviewed_by_id=None,
                    review_note=None,
                    reviewed_at=None,
                    history=history,
                    updated_at=now,
                )
                .returning(tasks)
            )
        )
        message = f"{user['name']} completed the task '{task['title']}'."
        if change_summary:
            message += f" Proposed change: {change_summary}."
            message += " The change is NOT applied yet. Approve it to apply the change."
        else:
            message += " Review the work and approve it."
        _notify(
            conn,
            task["given_by_type"],
            task["given_by_id"],
            task_id,
            "task_submitted",
            message,
        )
        return _task_view_for(conn, row, user)


@router.post("/tasks/{task_id}/approve")
def approve_task(
    task_id: int,
    payload: TaskReview | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    return _review_task(task_id, payload, user, approve=True)


@router.post("/tasks/{task_id}/reject")
def reject_task(
    task_id: int,
    payload: TaskReview | None = None,
    user: dict[str, Any] = Depends(require_permission),
) -> dict[str, Any]:
    return _review_task(task_id, payload, user, approve=False)
