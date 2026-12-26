"""PostgreSQL connection and schema setup, driven by db/db.schema.json."""

from __future__ import annotations

import json
import os
import re
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection, Engine

SCHEMA_PATH = Path(__file__).with_name("db.schema.json")
DEFAULT_DATABASE_URL = "postgresql+psycopg2://postgres:postgres@localhost:5432/hotel_db"


def database_url() -> str:
    return os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)


@lru_cache(maxsize=1)
def load_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _sql_type(name: str):
    if name == "integer":
        return Integer
    if name in ("float", "double"):
        return Float
    if name == "text":
        return Text
    if name == "boolean":
        return Boolean
    if name == "jsonb":
        return JSONB
    if name == "timestamp":
        return DateTime
    if name == "date":
        return Date
    if name.startswith("varchar(") and name.endswith(")"):
        return String(int(name[len("varchar(") : -1]))
    raise ValueError(f"Unsupported column type in {SCHEMA_PATH.name}: {name}")


def _server_default(value: Any, sql_type: str):
    if value == "now":
        return func.now()
    if sql_type == "jsonb":
        return text(f"'{json.dumps(value)}'::jsonb")
    if isinstance(value, bool):
        return text("true" if value else "false")
    if isinstance(value, (int, float)):
        return text(str(value))
    escaped = str(value).replace("'", "''")
    return text(f"'{escaped}'")


@lru_cache(maxsize=1)
def build_metadata() -> tuple[MetaData, dict[str, Table]]:
    schema = load_schema()
    metadata = MetaData()
    tables: dict[str, Table] = {}

    for table_name, spec in schema["tables"].items():
        columns = []
        for col_name, col in spec["columns"].items():
            sql_type = _sql_type(col["type"])
            args = []
            if col.get("references"):
                # use_alter lets branches.manager_id and employees.branch_id
                # reference each other without a table-creation cycle.
                fk_kwargs: dict[str, Any] = {
                    "name": f"fk_{table_name}_{col_name}",
                    "use_alter": True,
                }
                if col.get("ondelete"):
                    fk_kwargs["ondelete"] = col["ondelete"]
                args.append(ForeignKey(col["references"], **fk_kwargs))

            kwargs: dict[str, Any] = {
                "nullable": col.get("nullable", True),
                "primary_key": col.get("primary_key", False),
            }
            if col.get("autoincrement"):
                kwargs["autoincrement"] = True
            if col.get("unique"):
                kwargs["unique"] = True
            if col.get("index"):
                kwargs["index"] = True
            if "default" in col:
                kwargs["server_default"] = _server_default(col["default"], col["type"])
            columns.append(Column(col_name, sql_type, *args, **kwargs))

        table_items: list[Any] = list(columns)

        for idx, uq in enumerate(spec.get("unique_constraints", [])):
            uq_cols = uq["columns"]
            uq_name = uq.get("name") or f"uq_{table_name}_{'_'.join(uq_cols)}"
            table_items.append(UniqueConstraint(*uq_cols, name=uq_name))

        for fk in spec.get("foreign_key_constraints", []):
            fk_cols = fk["columns"]
            ref_cols = fk["ref_columns"]
            fk_kwargs = {
                "name": fk.get("name") or f"fk_{table_name}_{'_'.join(fk_cols)}",
                "use_alter": fk.get("use_alter", True),
            }
            if fk.get("ondelete"):
                fk_kwargs["ondelete"] = fk["ondelete"]
            table_items.append(ForeignKeyConstraint(fk_cols, ref_cols, **fk_kwargs))

        table = Table(table_name, metadata, *table_items)
        for ix in spec.get("indexes", []):
            ix_cols = ix["columns"]
            ix_name = ix.get("name") or f"ix_{table_name}_{'_'.join(ix_cols)}"
            Index(ix_name, *(table.c[c] for c in ix_cols))

        tables[table_name] = table

    return metadata, tables


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_engine(database_url(), pool_pre_ping=True, future=True)


def init_db() -> None:
    """Create all tables defined in db.schema.json if they do not exist yet.

    Does NOT run data or schema migrations automatically. Use
    scripts/migrate_multi_tenant.py for existing databases.
    """
    metadata, _ = build_metadata()
    metadata.create_all(get_engine())


@contextmanager
def get_connection() -> Iterator[Connection]:
    """Give a connection inside a transaction. Commits on success, rolls back on error."""
    with get_engine().begin() as conn:
        yield conn


# ---------------------------------------------------------------------------
# Endpoint permission helpers (configured in db.schema.json)
# ---------------------------------------------------------------------------


def _endpoint_regex(template: str) -> re.Pattern[str]:
    parts = re.split(r"(\{[^/]+\})", template)
    pattern = "".join(
        r"[^/]+" if part.startswith("{") and part.endswith("}") else re.escape(part)
        for part in parts
    )
    return re.compile(f"^{pattern}$")


def endpoint_matches(allowed: list[str], method: str, path: str) -> bool:
    """Check whether METHOD path is covered by a list like 'GET /branches/{branch_id}'."""
    if "*" in allowed:
        return True
    method = method.upper()
    for entry in allowed:
        entry_method, _, entry_path = entry.partition(" ")
        if entry_method.upper() != method:
            continue
        if entry_path == path or _endpoint_regex(entry_path).match(path):
            return True
    return False


def is_public_endpoint(method: str, path: str) -> bool:
    return endpoint_matches(load_schema()["permissions"]["public_endpoints"], method, path)


def always_allowed_endpoint(method: str, path: str) -> bool:
    """Endpoints any logged-in user needs: own tickets and notifications."""
    return endpoint_matches(
        load_schema()["permissions"].get("always_allowed", []), method, path
    )


def ticket_free_endpoint(method: str, path: str) -> bool:
    """Writes that do not need a ticket: login, tickets, task flow, notifications."""
    return endpoint_matches(
        load_schema()["permissions"].get("ticket_free", []), method, path
    )


def ticket_expiry_hours() -> float:
    """How long a pending ticket can be accepted. Default from the schema, or env."""
    value = os.getenv("TICKET_EXPIRY_HOURS")
    if value:
        try:
            return max(float(value), 0.001)
        except ValueError:
            pass
    hours = load_schema()["permissions"].get("ticket_expiry_hours", 24)
    return max(float(hours), 0.001)
