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
    layout.py              Room categories, floors, rooms, bulk rooms, room
                           detail and searchable room history
    locks.py               Room lock, unlock and lock history
    resources.py           Branch inventory resources and the CEO refill task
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
  db.schema.json           Tables, columns, foreign keys, endpoint policy
frontend/
  index.html               App shell: login, sidebar nav and one section per page
  styles.css               Styles (sidebar CRM layout, room tiles, badges)
  js/
    core.js                Shared state, API, messages, DOM/form helpers,
                           endpoint checks, applyChange for ticket writes
    permissions.js         Endpoint permission picker
    auth.js                Login tabs, submit, logout, session restore
    main.js                Boot, hash router (one page at a time), refresh
    dashboard.js           Summary cards with links to pages
    branches.js            Branches page
    employees.js           Employees page
    customers.js           Customers page (with search)
    stays.js               Stays page (check-in / check-out)
    layout.js              Rooms page: room board, room detail page, room
                           categories, floors, similar room add, room lock
    resources.js           Resources page: branch inventory and refill task
    availability.js        New booking page: availability board and guests
    bookings.js            Bookings page
    notifications.js       Notifications page and unread badge
    tasks.js               Tasks page and action panels
    tickets.js             Tickets page and CEO review buttons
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
  endpoint-policy helpers that read the `permissions` section of the same
  JSON: `endpoint_matches`, `is_public_endpoint`, `always_allowed_endpoint`
  and `ticket_free_endpoint`.
- `backend/tables.py` builds the metadata once and exports table objects
  (`ceos`, `branches`, `employees`, `tickets`, `floors`, `rooms`, `bookings`,
  `customers`, `stays`, `tasks`, `notifications`).

### Tables and relations

- `ceos`: CEO accounts. Login by unique name + password.
- `branches`: location, optional `manager_id`, legacy normal/deluxe room
  counts.
- `employees`: belongs to a branch, optional `manager_id`, free-text `role`
  name (a label only), salary, and a `permissions` JSON list of allowed
  endpoints (for example `GET /branches`, `POST /employees`).
- `room_categories`: room category names per branch (for example Standard,
  Deluxe, Suite). Rooms use the category name as `room_type`.
- `floors` -> `rooms`: both belong to a branch. Rooms store category
  (`room_type`), facilities, packages, notes.
- `bookings`: belongs to a branch, date range, guest count; unique `code`.
- `customers`: linked to a branch; unique `booking_id`; Aadhaar, phone, email,
  review state.
- `stays`: the actual stay of a customer; links a customer, branch, optional
  booking and room; check-in/out dates and timestamps; copied room type and
  number.
- `tickets`: requested by an employee for a branch; action (`METHOD /path`
  template, for example `POST /employees`), path values (`path_params`),
  payload, reason, status (`pending`/`accepted`/`declined`), CEO reviewer and
  note.
- `tasks`: title, branch, creator, assignee, giver (`given_by_type` is `ceo`
  or `employee`, plus `given_by_id`), forwarded_by, status, timer fields
  (`timer_minutes`, `timer_set_at`, `due_at`), submission summary, proposed
  change fields (`change_action`, `change_payload`, `change_summary`), review
  fields, full `history` JSON list, timestamps.
- `notifications`: for a user (`user_type` + `user_id`), optional task link,
  kind, message, read state.
- `room_locks`: every lock of a room, who locked it (`ceo` or `employee`),
  reason, time and who released it. A lock is active while `released_at` is
  null.
- `resources`: free inventory entries per branch (`name`, `quantity`,
  optional `unit` and `notes`, update time).

### Room locks

- `POST /rooms/{room_id}/lock` and `POST /rooms/{room_id}/unlock` act at
  once and are in `ticket_free`. They need the matching ticked endpoint.
- The room row is locked (`FOR UPDATE`) during a lock change, so a CEO lock
  and a manager lock do not both win.
- One active lock per room. A manager cannot lock or unlock a room held by a
  CEO lock. If a manager holds the lock and a CEO locks the room, the manager
  lock is released and the CEO lock starts. Only the employee who made a lock
  or a CEO can unlock it.
- `availability` marks locked rooms as not available. `POST /bookings`
  refuses locked rooms. Rooms include `active_lock`; `GET
  /rooms/{room_id}/locks` returns the active lock and its history.

### Resources and the fill task

- `GET /resources?branch_id=` lists a branch inventory (non-CEO users see
  only their own branch). `POST /resources`, `PATCH /resources/{resource_id}`
  and `DELETE /resources/{resource_id}` are ticket-aware: a CEO acts at once,
  a non-CEO write raises a ticket.
- `POST /resources/{resource_id}/request` (CEO) makes a task for the branch
  manager with the target quantity.
- The task change action `update_resource` (`resource_id`, `quantity`) is
  validated in `services/tasks.py` and applied only when the task giver
  approves the task.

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
- `always_allowed` endpoints work for every logged-in user: `/auth/me`, the
  ticket list, own notifications and marking them read.
- Any other endpoint needs an exact `METHOD /path` entry in the employee's
  `permissions` list. The CEO ticks these in the employee form.
- A path template with `{id}` matches the real path.
- No match means `403`.

There are no hardcoded roles. The employee `role` field is a free-text label
and gives no access. The CEO reads the full endpoint list from
`GET /permission-options` and ticks entries. An employee who creates or edits
another employee can only give endpoints that they already have.

### Branch scoping

`helpers.py` has `_require_branch_access(user, branch_id)`: the CEO can access
any branch; other users only their own `branch_id`. Routers call this check
for every branch-owned record. List endpoints filter by the user's branch for
non-CEO users.

## 5. Tickets (every non-CEO write)

Flow:

1. An employee calls any write endpoint (`POST`, `PATCH` or `DELETE`) that is
   not in `ticket_free` and that their endpoint list allows.
2. The router opens a connection and calls `_ticket_gate` in
   `services/tickets.py` before changing anything. A CEO skips the gate and
   the change runs directly.
3. `_ticket_gate` calls `_raise_ticket`. `_validate_ticket_request` validates
   the payload against the endpoint model, checks branch scope, checks floor
   and room ownership, checks booking rooms and checks that requested employee
   permissions are a subset of the requester's own. A bad request fails with
   `4xx` before any ticket exists. A reason (query value `reason`) is
   required.
4. The ticket is stored with status `pending`, who asked, branch, action
   (`METHOD /path` template), path values, payload and reason. The response is
   `202` with the ticket (passwords are removed from the ticket payload).
5. The CEO lists pending tickets and calls `accept` or `decline` with a note.
6. `_review_ticket` in `services/tickets.py`:
   - checks the user is CEO and the ticket is still pending;
   - on accept, calls `_apply_ticket`, which finds the real endpoint function
     and runs it with a CEO actor and the stored path values and payload, so
     the same code, checks and side effects run as a direct CEO action; if the
     endpoint raises, the ticket stays pending and the CEO sees the error;
   - on decline, stores the note without applying anything;
   - stores reviewer, note and time.
7. The requester can view only their own tickets; the CEO sees all.

Safety rules for approvals:

- One ticket is one fixed request. `action`, `path_params` and `payload` are
  stored when the ticket is raised. The accept call carries only an optional
  note, never an endpoint or payload.
- `request_hash` is a SHA-256 fingerprint of `action`, `path_params` and
  `payload`, saved with the ticket and checked again in `_apply_ticket`. If
  the stored request changed, accept returns `409`.
- Accept claims the ticket with a conditional update
  (`WHERE status = 'pending'`), so the same ticket cannot be applied twice.
  If applying fails, the claim is released and the ticket goes back to
  `pending`.
- Pending tickets expire after `ticket_expiry_hours` (24 by default in
  `db/db.schema.json`, or `TICKET_EXPIRY_HOURS`). `_review_ticket` refuses
  expired tickets with `409`; `_clean_ticket` adds `expired: true` so the list
  and dashboard can show it and hide the review buttons.
- The ticket row stores `expires_at` and `request_hash` next to the request.

`ticket_free` in the schema lists writes that never raise tickets: login,
creating tickets, accepting/declining tickets, the task actions, marking a
notification read and the read-only Aadhaar OCR endpoint. `POST /tasks` stays
CEO-only.

## 6. Task workflow

### States

`assigned` -> `in_progress` (timer started) -> `submitted` -> `approved` or
`rejected`. A rejected task can be submitted again (`submitted`).

### Roles inside a task

- **Assignee**: the employee the task is currently assigned to. Can set a
  timer (starts the timer and moves `assigned` to `in_progress`), submit work,
  and see the task.
- **Giver**: the person who assigned the current task to the assignee. For a
  CEO task the giver is the CEO; after the assignee forwards the task, the
  giver is that employee. The giver can set/change the timer, approve or
  reject the submission, and gets the completion and change information.
- **Other viewers**: the CEO can view all tasks. An employee with the
  `POST /tasks/{task_id}/forward` endpoint can view and forward branch tasks
  (the team-lead role, given by permission, not by role name). Other employees
  can view a task only if they are its assignee or its giver.
- Forwarding is allowed for the assignee when they have the forward endpoint,
  and only to an employee in the same branch.
- Only the assignee can submit; only the giver can approve or reject.

These rules live in `services/tasks.py`: `_is_task_assignee`, `_is_task_giver`,
`_can_view_task`, `_task_view_for`.

### Create

`POST /tasks` (CEO): picks any employee as assignee. Optional `timer_minutes`
sets `due_at`. A notification is sent to the assignee. History records the
creation.

### Forward

`POST /tasks/{id}/forward` (the assignee, with the forward endpoint): picks a
colleague in the same branch. Optional note and `timer_minutes`. The task's
assignee becomes that colleague and the giver becomes the forwarding employee
(`given_by_type = "employee"`, `given_by_id = forwarder id`). History records
the forward. The colleague gets a notification.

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
| `update_resource` | `resource_id`, `quantity` | Change a resource quantity in the task branch |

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

- `layout.py` manages room categories, floors and rooms. Read endpoints use
  the ticked endpoint list. Write endpoints check the endpoint list, and a
  non-CEO write goes through `_ticket_gate`, so it applies only after CEO
  accept.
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

- `core.js` owns shared state (`store.user` with `permissions`,
  `store.employeesCache`), token storage, `api()` and `uploadFile()` calls,
  `showMessage`/`clearMessage`, form and table helpers (`formValues`,
  `addOptionalNumber`, `dropEmpty`, `cell`, `actionButton`), status labels and
  `formatWhen`.
- `core.js` exposes `hasPermission`, `hasAnyPermission` and `canManage` for
  page visibility based only on the ticked endpoint list. It also exposes
  `applyChange(method, path, payload)`: for a non-CEO write it asks for a
  reason, adds it as `?reason=`, calls the API and shows the ticket message
  when the server returns `202`. `submitChange` is the older form helper that
  also shows the ticket message.
- `permissions.js` loads endpoint options for the CEO (`GET
  /permission-options`) or uses the user's own list for a non-CEO, then builds
  the checkbox picker used by the employee and branch-manager forms.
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

1. Applies page visibility: a sidebar page is shown only when the CEO or the
   endpoint list allows one of its read endpoints. Dashboard, Tickets and
   Notifications are always shown.
2. Loads branches when the user has `GET /branches`.
3. Loads employees when the user has an employee endpoint, and calls
   `populateManagerSelect()` in `tasks.js` so the CEO task form has employees.
4. Loads notifications, then routes to and loads the current page.

### Display rules

- Only CEOs see the task creation box.
- The layout editing card appears when the user has a layout write endpoint.
  Room edit/delete buttons in the room page follow the same check.
- Task action buttons appear based on server flags in each task view
  (`can_forward`, `can_set_timer`, `can_submit`, `can_review`).
- A user without access to a page is sent back to `#/dashboard`.

## 10. Error handling

- Routers raise `HTTPException` with a status code and a short `detail`.
- Validation errors return `422` with a list of messages; the frontend joins
  them into one message.
- Permission failures return `401` (not logged in / bad token) or `403`
  (endpoint not in the user's list, or another branch).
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
