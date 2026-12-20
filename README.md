# Hotel Backend and Manager UI

A hotel management backend built with FastAPI and PostgreSQL. It has a small
browser UI served from the same app. It covers:

- CEO, manager, receptionist and staff roles with JWT login
- Branches, employees, rooms, floors and room layout
- Room availability, bookings, customers and stays
- Check-in and check-out tracking
- Aadhaar OCR from uploaded cards, letters and screenshots
- Tickets for changes that need CEO approval
- A task flow: CEO -> manager -> employee, with timers and approval of
  proposed changes (salary, branch settings, employee details)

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

Tables are created from `db/db.schema.json` when the app starts.

Aadhaar OCR needs Tesseract. A local bundled copy is kept in `.ocr/` (not in
the git repository). If Pillow is installed, unclear images are upscaled
before OCR.

## First use

1. Register the CEO on the login page (`POST /ceos/register`).
2. Log in as CEO, create a branch, then create employees for that branch.
3. Managers can create branches and employees, but these changes go through a
   ticket and are applied only after the CEO accepts them.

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
  db.schema.json    Single source of truth for tables and role permissions
frontend/
  index.html        Single page UI
  styles.css        Styles
  js/               Feature modules (see below)
```

Frontend modules in `frontend/js/`:

| File | Purpose |
| --- | --- |
| `core.js` | Session, API calls, messages, form and table helpers |
| `auth.js` | Login, logout, first screen |
| `main.js` | App start and refresh of all sections |
| `branches.js` | Branch list and forms |
| `employees.js` | Employee list and forms |
| `customers.js` | Customer list, review and forms |
| `stays.js` | Stay list, check-in and check-out |
| `layout.js` | Floors and rooms editor (CEO only) |
| `availability.js` | Room availability and new booking with OCR |
| `bookings.js` | Booking list |
| `notifications.js` | Notification list |
| `tasks.js` | Task list, task panels and approval |
| `tickets.js` | Ticket list and CEO review |

## More docs

- [DECISIONS.md](DECISIONS.md): decisions from the owner and what they mean.
- [ARCHITECTURE.md](ARCHITECTURE.md): how the system is built and how data flows.
