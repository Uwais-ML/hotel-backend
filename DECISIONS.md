# Decisions

This file records the owner's decisions and requirements for the project. It
does not list implementation details; see `ARCHITECTURE.md` for those.

## 1. Branch scoping

Decision: managers and receptionists can only touch data in their own branch.

Effect:
- A non-CEO user sees only branches, employees, rooms, bookings, customers,
  stays, tasks and notifications of their own branch.
- Access to another branch is refused by the backend, not only hidden in the UI.

## 2. Changes to major data go through tickets

Decision: non-CEO changes to major endpoints (branches and employees) must go
through a ticket. A CEO accepts or declines the ticket. A reason is required.

Effect:
- Manager create/update/delete on branches and employees, and receptionist
  branch updates, return `202` with a pending ticket instead of applying the
  change.
- The change is applied only when the CEO accepts. A decline needs a reason.
- Layout changes (floors and rooms) are CEO-only and do not use tickets.

## 3. Task flow: CEO -> manager -> employee

Decision:

> CEO wants he can forward to manager and manager can forward to any employee.
> They will set a timer. When the manager or other employee does that work it
> won't immediately be applied. The task giver would be sent what the manager
> did, like salary decreasing or cost cutting or increasing something. When he
> approves only then the job gets applied.

Effect:
- The CEO gives a task to a manager of a branch.
- The manager can forward the task to any employee in the same branch, with an
  optional note and timer.
- The employee (or the manager) does the work, writes a summary, and can propose
  one change:
  - update an employee's salary
  - update branch settings (location, room counts)
  - update employee details (name, role, email, branch, manager, salary)
- The proposed change is stored with the task. It is not applied at submit time.
- The task giver gets a notification and must approve or reject.
- On approve, the change is applied and recorded. On reject, a reason is
  required and the assignee can submit again.
- Timers can be set or changed by the task giver; the due time is shown.

## 4. Aadhaar OCR must not depend on one card format

Decision:

> Make sure it's not hardcoded on just this format or card. It must handle
> cards, Aadhaar letters and screenshots. When the text is unclear, allow
> manual entry.

Effect:
- OCR reads several page layouts, not one fixed card template.
- Extracted fields are checked, and unclear images can be corrected by hand in
  the UI before booking.

## 5. Clean, modular files, DB code separate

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

## 6. Keep the response simple

Decision: use short, simple English in chat replies and docs. Say what was
checked and what was not checked.
