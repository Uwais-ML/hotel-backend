# Hotel Backend and Manager UI

A hotel management backend built with FastAPI and PostgreSQL. It has a small
browser UI served from the same app. It covers:

- CEO accounts and employee logins. An employee has a free-text role name and
  an explicit list of allowed endpoints. There are no hardcoded roles
- Branches, employees, room categories, floors and a room board
- Similar room bulk add (for example 3 similar rooms after room 101)
- Room detail page with today status and searchable guest history
- Room availability, bookings, customers and stays
- Check-in and check-out tracking
- Aadhaar OCR from uploaded cards, letters and screenshots
- Tickets for every create, edit and delete made by an employee. The CEO
  accepts or declines the ticket, and the change is applied only after accept.
  Each ticket holds one fixed request, can be reviewed once, and expires after
  24 hours by default
- A task flow: CEO -> employee (who can forward to a colleague), with timers
  and approval of proposed changes (salary, branch settings, employee details)

## Quick start

1. Make sure PostgreSQL is running and create a database (for example `hotel_db`).

2. Create a `.env` file from `.env.example` and set `DATABASE_URL` and
   `JWT_SECRET_KEY`.

```bash
cp .env.example .env
```

3. Install the Python packages.

```bash
pip install -r requirements.txt
```

4. Start the app from the project root.

```bash
uvicorn backend.app:app --reload
```

- UI: `http://127.0.0.1:8000/ui/`
- API docs: `http://127.0.0.1:8000/docs`
- Health check: `http://127.0.0.1:8000/health`

Tables are created from `db/db.schema.json` when the app starts. If you already
have an older database, add the two new ticket columns (`expires_at` and
`request_hash`) or recreate the database.

Aadhaar OCR needs Tesseract. A local bundled copy is kept in `.ocr/` (not in
the git repository). If Pillow is installed, unclear images are upscaled
before OCR.

## First use

1. Register the CEO on the login page (`POST /ceos/register`).
2. Log in as CEO, create a branch (with or without a manager login). You can
   also make the branch manager in the same form. Tick the endpoints the
   manager can use. Leave all unticked to give no access yet.
3. On the Rooms page, add room categories (for example Standard, Deluxe,
   Suite), a floor, then rooms. Set "Similar rooms" to add several rooms with
   the same details at once.
4. Employees only get the access the CEO ticks for them. Every create, edit or
   delete an employee makes returns a ticket (`202`). The change is applied
   only after the CEO accepts the ticket. The role name is free text and gives
   no access by itself.

The UI is split into pages: Dashboard, Branches, Rooms, New booking, Bookings,
Stays, Customers, Employees, Tasks, Tickets and Notifications. Each room also
has its own page at `#/room/<id>` from the room board.

## Project layout

```
backend/
  app.py            FastAPI entry point (routers, static UI, health)
  routers/          One file per feature: HTTP endpoints
  services/         Business logic shared by routers (hotel, tickets, tasks)
  models.py         Request and response models (Pydantic)
  deps.py           Login and permission checks
  helpers.py        Small common helpers (lookups, validation, time)
  tables.py         SQLAlchemy table exports
  security.py       Password hashing and JWT
  ocr.py            Aadhaar OCR and field extraction
db/
  database.py       Connection, schema load, table creation, permissions
  db.schema.json    Single source of truth for tables and the endpoint policy
frontend/
  index.html        App shell: login plus one section per page
  styles.css        Styles
  js/               Feature modules (see below)
```

Frontend modules in `frontend/js/`:

| File | Purpose |
| --- | --- |
| `core.js` | Session, API calls, messages, form and table helpers, endpoint checks, `applyChange` (asks a reason and handles ticket replies) |
| `permissions.js` | Endpoint permission picker used by the employee and branch-manager forms |
| `auth.js` | Login, logout, first screen |
| `main.js` | App start, hash routes (one page at a time), refresh |
| `dashboard.js` | Summary cards with links to pages |
| `branches.js` | Branch list and forms (manager can be made with the branch) |
| `employees.js` | Employee list and forms |
| `customers.js` | Customer list, review and forms |
| `stays.js` | Stay list, check-in and check-out |
| `layout.js` | Room board, room detail page, categories, floors, similar rooms (editing shown to users with the matching endpoints) |
| `availability.js` | New booking page: availability board and guests with OCR |
| `bookings.js` | Booking list |
| `notifications.js` | Notification list |
| `tasks.js` | Task list, task panels and approval |
| `tickets.js` | Ticket list and CEO review |

## More docs

- [DECISIONS.md](DECISIONS.md): decisions from the owner and what they mean.
- [ARCHITECTURE.md](ARCHITECTURE.md): how the system is built and how data flows.
