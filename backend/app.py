"""FastAPI application entry point: routers, static UI and health check."""

from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
for _path in (str(PROJECT_ROOT), str(BACKEND_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from dotenv import load_dotenv

load_dotenv(PROJECT_ROOT / ".env")

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from backend.routers import (
    ai_agent,
    auth,
    availability,
    billing,
    bookings,
    branches,
    customers,
    employees,
    layout,
    locks,
    notifications,
    resources,
    stays,
    tasks,
    tickets,
    whatsapp,
)
from db.database import init_db


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="Hotel Backend", lifespan=lifespan)


@app.middleware("http")
async def no_cache_ui(request, call_next):
    """Make the browser and proxy check for a new UI file on every load."""
    response = await call_next(request)
    if request.url.path.startswith("/ui"):
        response.headers["Cache-Control"] = "no-cache"
    return response


FRONTEND_DIR = PROJECT_ROOT / "frontend"
if FRONTEND_DIR.is_dir():
    app.mount("/ui", StaticFiles(directory=FRONTEND_DIR, html=True), name="ui")

for _router in (
    auth.router,
    branches.router,
    employees.router,
    customers.router,
    stays.router,
    layout.router,
    locks.router,
    resources.router,
    availability.router,
    bookings.router,
    tasks.router,
    notifications.router,
    tickets.router,
    billing.router,
    whatsapp.router,
    ai_agent.router,
):
    app.include_router(_router)


@app.get("/", include_in_schema=False)
def frontend_redirect() -> RedirectResponse:
    return RedirectResponse(url="/ui/")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
