# Decisions

This file records the owner's decisions and requirements for the project. It
does not list implementation details; see `ARCHITECTURE.md` for those.

## 1. Branch scoping

Decision: non-CEO employees can only touch data in their own branch.

Effect:
- A non-CEO user sees only branches, employees, rooms, bookings, customers,
  stays, tasks and notifications of their own branch.
- Access to another branch is refused by the backend, not only hidden in the UI.

## 2. No hardcoded roles. Access is ticked per endpoint

Decision:

> When the CEO creates a branch, he can create a manager, or he can create an
> employee and can name that employee and give the employee access by clicking
> on the endpoints that are available. The role name is only a name. There are
> no hardcoded roles like manager or receptionist.

Effect:
- The employee `role` field is free text. It gives no access by itself.
- An employee's access is the list of endpoints the CEO ticked, for example
  `GET /branches` or `POST /employees`. All checks use this list.
- The CEO can see the full endpoint list (`GET /permission-options`) and tick
  endpoints in the employee form and in the branch-manager part of the branch
  form.
- An employee who can create or edit employees can only give access that they
  already have.
- The CEO can create branches, managers and other employees directly, alone or
  in the same form. A branch and its manager can be made in one step.

## 3. Every non-CEO write goes through a ticket

Decision:

> Every decision of read and write should go through a ticket. If you give the
> manager the permission, the manager will create an employee and submit it.
> When the CEO approves, then only it will be created. The manager can also
> request a removal of things and raise a ticket.

Effect:
- Any employee create, edit or delete on branches, employees, room categories,
  floors, rooms, bookings, customers and stays (including check-in and
  check-out) returns `202` with a pending ticket. Nothing changes yet.
- A reason is required for every ticket.
- The CEO accepts or declines each ticket with a note. On accept, the same
  endpoint runs as a CEO action, so all normal checks and effects still apply.
  If the change cannot be applied, the ticket stays pending and the CEO sees
  the error.
- Reads (`GET`) need no ticket. They follow the ticked endpoint list.
- Login, ticket handling, task actions and marking a notification read do not
  raise tickets.

## 4. Task flow: CEO -> employee -> colleague

Decision:

> CEO wants he can forward to manager and manager can forward to any employee.
> They will set a timer. When the manager or other employee does that work it
> won't immediately be applied. The task giver would be sent what the manager
> did, like salary decreasing or cost cutting or increasing something. When he
> approves only then the job gets applied.

Effect:
- The CEO gives a task to any employee.
- The assignee can forward the task to any colleague in the same branch when
  they have the task forward endpoint, with an optional note and timer.
- The assignee does the work, writes a summary, and can propose
  one change:
  - update an employee's salary
  - update branch settings (location, room counts)
  - update employee details (name, role, email, branch, manager, salary)
- The proposed change is stored with the task. It is not applied at submit time.
- The task giver gets a notification and must approve or reject.
- On approve, the change is applied and recorded. On reject, a reason is
  required and the assignee can submit again.
- Timers can be set or changed by the task giver; the due time is shown.

## 5. Aadhaar OCR must not depend on one card format

Decision:

> Make sure it's not hardcoded on just this format or card. It must handle
> cards, Aadhaar letters and screenshots. When the text is unclear, allow
> manual entry.

Effect:
- OCR reads several page layouts, not one fixed card template.
- Extracted fields are checked, and unclear images can be corrected by hand in
  the UI before booking.

## 6. Clean, modular files, DB code separate

Decision:

> Separate files, keep clean, minimal, easy-to-read modular code files. Only
> then separate DB-related issues into a separate folder, and so on.

Effect:
- Backend is split by feature into routers and services, with small support
  files for models, helpers and dependencies.
- All database code (connection, schema, table creation, permission lookup)
  lives only in `db/`.
- Frontend is split into one module per feature under `frontend/js/`.
- No single large script remains on either side.

## 7. Flexible rooms, room board and a multi-page UI

Decision:

> Make room categories flexible. The hotel can name its own categories. In the
> floor section add a "similar" option: choose a number of similar rooms and
> they are added with the same details. The UI must have pages that each do one
> thing, like a professional CRM. Add a room board where you click a room to
> see its details on its own page, with searchable guest history.

Effect:
- Room categories are stored per branch and can be named freely. The CEO or
  an employee with the category endpoints can add, rename and delete them
  (employee changes go through a ticket).
- A branch can be made with its manager login and that manager's endpoints in
  one step. A branch does not need a manager to exist; the CEO can set the
  manager later on the Branches page.
- Adding a room accepts "Similar rooms" (count). The room numbers count up from
  the first number and each room gets the same category, facilities and
  packages.
- The UI has a sidebar and one page per task. Each room has its own page with
  details, today status and a search box over its guest history.

## 8. Ticket safety: one request, one use, short life

Decision:

> When the CEO approves a ticket, that approval must not be used to approve
> other things. It must have an expiry. The manager must not get direct access
> to major endpoints. The ticket asks for one action, the CEO side runs that
> action and returns the result.

Effect:
- A ticket stores one fixed request: the endpoint, the path values and the
  validated payload. The accept call carries only an optional note. The CEO
  side can never supply a different endpoint or payload.
- A fingerprint (`request_hash`) of the stored request is checked again at
  accept time. If the stored action, path or payload changed, the ticket is
  refused.
- Each ticket can be reviewed once. Accept first claims the ticket with a
  conditional update, so two accepts cannot both apply it.
- A pending ticket expires after `ticket_expiry_hours` (24 hours by default in
  `db/db.schema.json`; `TICKET_EXPIRY_HOURS` can override it). An expired
  ticket cannot be accepted or declined. The list shows it as expired. The
  employee raises a new ticket if the work is still needed.
- If an accepted ticket cannot be applied (for example the record now
  conflicts), the change is not applied and the ticket goes back to pending
  with the error shown to the CEO.

## 9. Keep the response simple

Decision: use short, simple English in chat replies and docs. Say what was
checked and what was not checked.

## 10. Room locking: CEO lock beats manager lock

Decision: rooms can be locked. A CEO lock always wins over a manager lock.

Effect:
- Locking and unlocking take effect at once; they do not need a ticket.
- A manager can lock and unlock a room with the matching endpoint ticked.
- A manager cannot change or remove a CEO lock, and cannot lock a room that
the CEO locked.
- When a CEO locks a room that a manager locked, the manager lock ends and
the CEO lock takes its place. The lock table keeps the old lock as history.
- A locked room is not available for new bookings and shows as locked on the
room board, the room page and the booking board.

## 11. Resources: a free table per branch

Decision: the CEO can pick a branch and see the resources in its inventory.
The CEO can add resources and ask the branch manager to fill something up.

Effect:
- Resources are free entries: a name, a quantity, an optional unit and notes,
for each branch. The names are not fixed by code.
- A CEO adds, edits and deletes resources at once. A non-CEO change raises a
ticket.
- The CEO can ask the branch manager to fill a resource up. This gives the
manager a task with the target quantity.
- The manager completes the task with a proposed new quantity. The quantity
is applied only when the task giver (the CEO) approves it.
