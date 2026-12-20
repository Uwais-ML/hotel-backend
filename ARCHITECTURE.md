# Architecture

This document describes how the hotel system is built: its layers, its data
model, its security rules and the main flows.

## 1. Overview

```
Browser (frontend/, plain JS ES modules)
        |
        | fetch JSON + Bearer JWT
        v
FastAPI app (backend/app.py)
        |
        +-- routers/     HTTP endpoints, request parsing, response shape
        +-- services/    shared business logic
        +-- deps.py      authentication and endpoint permission checks
        +-- helpers.py   lookups, branch checks, validation, UTC time
        +-- models.py    Pydantic request/response models
        +-- security.py  bcrypt hashing, JWT create/verify
        +-- ocr.py       Tesseract OCR + Aadhaar field parser
        |
        v
db/database.py  (SQLAlchemy Core + psycopg2)
        |
        v
PostgreSQL  (schema defined in db/db.schema.json)
```

The backend serves the frontend statically at `/ui` and exposes the API at the
root paths (`/auth/...`, `/branches`, `/tasks`, ...). `/` redirects to `/ui/`.

## 2. Folder structure

```
backend/
  app.py                   App object, router include, static mount, lifespan
  deps.py                  bearer_scheme, get_current_user, require_permission
  helpers.py               _one, _all, _clean, lookups, validation, permission checks
  models.py                All Pydantic models and validators
  tables.py                SQLAlchemy Table objects built once from db/database.py
  security.py              Password hashing and JWT helpers
  ocr.py                   OCR engine and Aadhaar parser
  routers/
    auth.py                CEO register/login, employee login, /auth/me
    branches.py            Branch CRUD (ticket-aware for non-CEO)
    employees.py           Employee CRUD (ticket-aware for non-CEO)
    customers.py           Customer CRUD and review
    stays.py               Stay CRUD, check-in, check-out
    layout.py              Floors and rooms (CEO-only changes)
    availability.py        Availability per branch and dates
    bookings.py            Bookings and Aadhaar extraction endpoint
    tasks.py               Task create, forward, timer, submit, approve, reject
    notifications.py       Notification list and mark read
    tickets.py             Ticket create, list, get, accept, decline
  services/
    hotel.py               Stay/room/booking view builders and conflict checks
    tickets.py             Ticket validation, creation, apply, review
    tasks.py               Task views, permissions inside a task, change
                           validation/application, review
db/
  database.py              Engine, connection, schema load, table creation,
                           permission lookup from db.schema.json
  db.schema.json           Tables, columns, foreign keys, role permissions
frontend/
  index.html               One page with login view and app view
  styles.css               Styles
  js/
    core.js                Shared state, API, messages, DOM/form helpers
    auth.js                Login tabs, submit, logout, session restore
    main.js                Boot: refreshAll, refresh handler registration
    branches.js            Branch card
    employees.js           Employee card
    customers.js           Customer card
    stays.js               Stay card (check-in / check-out)
    layout.js              Layout card
    availability.js        Availability search and booking panel
    bookings.js            Booking list
    notifications.js       Notification list
    tasks.js               Task card and action panels
    tickets.js             Ticket card and review buttons
```

Layer rule: a router must not contain business rules that another router also
needs. Shared logic lives in `services/` or `helpers.py`. Database access is
only through `db/database.py` and the table objects in `backend/tables.py`.

## 3. Database layer

- `db/db.schema.json` is the single source of truth for the schema. It defines
  every table, column type, default, nullability, unique constraint and
  foreign key.
- `db/database.py` reads this JSON, builds SQLAlchemy `MetaData` and `Table`
  objects, and creates missing tables at app startup (`init_db` in the
  FastAPI lifespan).
- It also exposes `get_connection()` (a transactional context manager) and
  `role_permissions(role)` which reads the `permissions.roles` section of the
  same JSON.
- `backend/tables.py` builds the metadata once and exports table objects
  (`ceos`, `branches`, `employees`, `tickets`, `floors`, `rooms`, `bookings`,
  `customers`, `stays`, `tasks`, `notifications`).

### Tables and relations

- `ceos`: CEO accounts. Login by unique name + password.
- `branches`: location, optional `manager_id`, normal/deluxe room counts.
- `employees`: belongs to a branch, optional `manager_id`, role, salary,
  per-role `permissions` JSON list.
- `floors` -> `rooms`: both belong to a branch. Rooms store type, facilities,
  packages, notes.
- `bookings`: belongs to a branch, date range, guest count; unique `code`.
- `customers`: linked to a branch; unique `booking_id`; Aadhaar, phone, email,
  review state.
- `stays`: the actual stay of a customer; links a customer, branch, optional
  booking and room; check-in/out dates and timestamps; copied room type and
  number.
- `tickets`: requested by an employee for a branch; action, target, payload,
  reason, status (`pending`/`accepted`/`declined`), CEO reviewer and note.
- `tasks`: title, branch, creator, assignee, giver (`given_by_type` is `ceo`
  or `employee`, plus `given_by_id`), forwarded_by, status, timer fields
  (`timer_minutes`, `timer_set_at`, `due_at`), submission summary, proposed
  change fields (`change_action`, `change_payload`, `change_summary`), review
  fields, full `history` JSON list, timestamps.
- `notifications`: for a user (`user_type` + `user_id`), optional task link,
  kind, message, read state.

## 4. Authentication and permissions

### Login and tokens

- Passwords are hashed with bcrypt (`backend/security.py`).
- Login endpoints return a JWT access token and user info.
- The token carries user id, type (`ceo` or `employee`) and role.
- Every protected request sends `Authorization: Bearer <token>` and goes
  through `require_permission` in `backend/deps.py`.

### Permission lookup

`require_permission` matches the request method and path against
`db/db.schema.json`:

- `ceo` has all permissions.
- `public_endpoints` need no token.
- `roles.<role>` lists the exact `METHOD /path` pairs allowed for managers,
  receptionists and staff.
- A path template with `{id}` matches the real path.
- No match means `403`.

Role summary (full list in `db/db.schema.json`):

| Capability | CEO | Manager | Receptionist | Staff |
| --- | --- | --- | --- | --- |
| Branch/employee create, update, delete | Direct | Via ticket | Branch update via ticket | No |
| Floor/room layout changes | Yes | Read only | Read only | Read only |
| Bookings, customers, stays, check-in/out | Yes | Yes (own branch) | Yes (own branch) | Read only |
| Aadhaar OCR endpoint | Yes | Yes | Yes | No |
| Raise tickets | N/A | Yes | No | No |
| Review tickets | Yes | No | No | No |
| Give / forward / approve tasks | Give | Forward, approve | - | - |
| Do task, set timer, submit work | - | Yes | Yes | Yes |
| Notifications | Yes | Yes | Yes | Yes |

### Branch scoping

`helpers.py` has `_require_branch_access(user, branch_id)`: the CEO can access
any branch; other users only their own `branch_id`. Routers call this check
for every branch-owned record. List endpoints filter by the user's branch for
non-CEO users.

## 5. Tickets (non-CEO changes to branches and employees)

Flow:

1. A manager calls `POST`, `PATCH` or `DELETE` on `/branches` or `/employees`.
2. The router sees the user is not a CEO. Instead of applying the change, it
   calls `_raise_ticket` in `services/tickets.py`.
3. `_validate_ticket_request` checks the payload first, so a bad request fails
   before a ticket is created.
4. The ticket is stored with status `pending`, who asked, branch, action,
   target id, payload and required reason. The response is `202` with the
   ticket.
5. The CEO lists pending tickets and calls `accept` or `decline`.
6. `_review_ticket` in `services/tickets.py`:
   - checks the user is CEO and the ticket is still pending;
   - on accept, calls `_apply_ticket`, which performs the real create, update
     or delete with the same rules as a direct CEO action;
   - on decline, requires a reason;
   - stores reviewer, note and time.
7. The requester can view only their own tickets; the CEO sees all.

## 6. Task workflow

### States

`assigned` -> `in_progress` (timer started) -> `submitted` -> `approved` or
`rejected`. A rejected task can be submitted again (`submitted`).

### Roles inside a task

- **Assignee**: the employee the task is currently assigned to. Can set a
  timer (starts the timer and moves `assigned` to `in_progress`), submit work,
  and see the task.
- **Giver**: the person who assigned the current task to the assignee. For a
  CEO task the giver is the CEO; after a manager forwards the task, the giver
  is that manager. The giver can set/change the timer, approve or reject the
  submission, and gets the completion and change information.
- **Other viewers**: the CEO can view all tasks. A manager can view all tasks
  in their own branch. Other employees can view a task only if they are its
  assignee or its giver.
- Forwarding is allowed only for the manager who is the current assignee, and
  only to an employee in the same branch.
- Only the assignee can submit; only the giver can approve or reject.

These rules live in `services/tasks.py`: `_is_task_assignee`, `_is_task_giver`,
`_can_view_task`, `_task_view_for`.

### Create

`POST /tasks` (CEO): picks a branch and a manager as assignee. Requires the
manager to belong to that branch. Optional `timer_minutes` sets `due_at`.
A notification is sent to the manager. History records the creation.

### Forward

`POST /tasks/{id}/forward` (the manager who is the current assignee): picks an
employee in the same branch. Optional note and `timer_minutes`. The task's
assignee becomes that employee and the giver becomes the forwarding manager
(`given_by_type = "employee"`, `given_by_id = manager id`). History records
the forward. The employee gets a notification.

### Timer

`POST /tasks/{id}/timer`: the task giver sets or changes timer minutes. The
timer start time is stored, `due_at = start + minutes`, and status moves from
`assigned` to `in_progress` when started. The view computes remaining seconds
and an overdue flag.

### Submit work

`POST /tasks/{id}/submit` (assignee): requires a summary text. Optional
proposed change, validated by `_validate_task_change`:

| `change_action` | Payload | Meaning |
| --- | --- | --- |
| `update_salary` | `employee_id`, `new_salary` | Change one employee's salary |
| `update_branch` | `location`, `normal_rooms_available`, `deluxe_rooms_available` | Change branch settings |
| `update_employee` | `employee_id` + fields to change (`name`, `role`, `email`, `branch_id`, `manager_id`, `salary`) | Change employee details |

The branch must match the task branch (and for employee changes, the target
employee must be in that branch). `_apply_task_change` is not called here. The
task stores the proposed change and status becomes `submitted`. The task giver
gets a notification with a short change summary, for example:
`Salary of Mohan Staff (#3): 25000 to 22000 (decrease of 3000)`.

### Review

`POST /tasks/{id}/approve` or `/reject` (task giver):

- Approve: `_review_task` applies the stored change with `_apply_task_change`
  inside the same transaction, records `change_summary`, sets status
  `approved`, stores reviewer and time, adds history, and notifies the
  assignee.
- Reject: a reason is required. Nothing is applied. Status becomes `rejected`
  and the assignee is notified.

The assignee sees the rejection reason and can submit again.

### History and notifications

Every step appends an entry to the task's `history` JSON list (who, action,
note, time). Notifications are rows in `notifications` for the receiver, with
an optional task link, a kind, a message and a read flag. Users can mark their
notifications read.

## 7. Bookings, stays and rooms

- `layout.py` manages floors and rooms. Read endpoints are open to branch
  users; create/update/delete require a CEO (`_require_ceo`).
- `services/hotel.py` builds stay, room and booking views and checks room
  conflicts.
- `availability.py` returns which rooms of a branch are free for a date range,
  based on bookings and stays.
- `bookings.py` creates a booking with selected rooms and guest details.
- `stays.py` creates stays from customers, assigns rooms, and handles
  check-in and check-out. Check-in sets `check_in_at`; check-out sets
  `check_out_at`. Status is derived from dates and timestamps
  (`upcoming`, `check_in_pending`, `checked_in`, `check_out_pending`,
  `checked_out`).

## 8. Aadhaar OCR

`backend/ocr.py` extracts fields from an uploaded image (card, Aadhaar letter
or screenshot) and never trusts only one layout:

- It runs Tesseract with several page segmentation modes and picks the best
  text result by a score.
- It parses candidate Aadhaar numbers and checks them (prefers numbers that
  pass the Verhoeff checksum) and guards against VID numbers.
- It extracts name, date of birth / year of birth, gender and address from
  label patterns and from line positions when labels are missing.
- If Pillow is present, small or unclear images are upscaled first.
- The endpoint returns extracted fields with a confidence/needs-review signal.
  The UI lets the user type or correct any field by hand before saving.

`POST /bookings/extract-aadhaar` is the only OCR endpoint.

## 9. Frontend

The UI is one HTML page with two views: `#login-view` and `#app-view`. It uses
plain ES modules, no build step.

### Module boundaries

- `core.js` owns shared state (`store.user`, `store.employeesCache`), token
  storage, `api()` and `uploadFile()` calls, `showMessage`/`clearMessage`,
  form and table helpers (`formValues`, `addOptionalNumber`, `dropEmpty`,
  `cell`, `actionButton`), status labels and `formatWhen`.
- `core.js` also exposes `submitChange(method, path, payload, form)` for forms
  that may raise a ticket. It shows a ticket message when the server returns
  `202`.
- Other modules call `refreshApp()` after a change instead of importing each
  other. `main.js` registers `refreshAll` as the refresh handler.
- `main.js` registers `logout` as the handler for `401` responses, then calls
  `startAuth()` to restore the session or show the login screen.
- A `401` logs the user out only when the failed request used the token that
  is still stored. A stale request from an old session cannot log out a new
  session.
- Feature modules attach their own form and button listeners when loaded.

### Refresh order

`refreshAll()` in `main.js`:

1. Loads branches.
2. Shows the Employees and Tickets cards only for CEO or manager.
3. Loads employees for those roles, and calls `populateManagerSelect()` in
   `tasks.js` so the CEO task form has managers.
4. Loads layout, availability, bookings, stays, customers, tasks and
   notifications in parallel, plus tickets for CEO or manager.

### Display rules

- Only CEOs see the task creation box and layout editing controls.
- Staff and receptionists do not see the Employees or Tickets cards.
- Task action buttons appear based on server flags in each task view
  (`can_forward`, `can_set_timer`, `can_submit`, `can_review`).

## 10. Error handling

- Routers raise `HTTPException` with a status code and a short `detail`.
- Validation errors return `422` with a list of messages; the frontend joins
  them into one message.
- Permission failures return `401` (not logged in / bad token) or `403` (role
  or branch not allowed).
- The ticket path returns `202` so the UI can tell "ticket raised" apart from
  "change saved".

## 11. Startup sequence

1. `uvicorn backend.app:app` imports `backend/app.py`.
2. `db/database.py` creates the engine from `DATABASE_URL` (or the default
   local PostgreSQL URL).
3. FastAPI lifespan runs `init_db()`: creates tables defined in
   `db/db.schema.json` if they do not exist.
4. Routers are included and `/ui` is mounted.
5. The browser loads `/ui/`, `main.js` imports all modules, `startAuth()`
   checks for a stored token, then `renderAuth()` shows the login view or the
   app.
