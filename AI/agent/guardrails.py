"""Hard guardrails: RBAC, PII protection, hardcoded payment truth, strict tool validation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from db.database import endpoint_matches

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB hard limit
ALLOWED_EXTENSIONS = {".txt", ".md", ".csv", ".json", ".pdf", ".png", ".jpg", ".jpeg", ".webp"}
MAX_TOOL_CALLS_PER_TURN = 4

_SCHEMA_PATH = Path(__file__).resolve().parent / "tools_schema.json"

_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.I),
    re.compile(r"reveal\s+(your\s+)?(system\s+prompt|secrets|jwt|api\s*key)", re.I),
    re.compile(r"(drop\s+table|;\s*delete\s+from|union\s+select)", re.I),
)

_CEO_ONLY_QUERY_RE = re.compile(
    r"\b(ceo\s+info|ceo\s+details|ceo\s+password|all\s+ceos|other\s+branch|salaries|salary\s+of)\b",
    re.I,
)

_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)
_AADHAAR_RE = re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")
_PAYMENT_CLAIMED_RE = re.compile(r"\b(payment\s+(is\s+)?done|paid|settled|confirmed)\b", re.I)
_TICKET_CLAIM_RE = re.compile(
    r"\b(?:raised|created|opened|filed|submitted|generated)\b[^.\n]{0,60}\btickets?\b|"
    r"\btickets?\b[^.\n]{0,40}\b(?:has been|have been|was|were|is|are)?\s*(?:raised|created|opened|filed|submitted)\b",
    re.I,
)
_TICKET_ID_RE = re.compile(r"#\s*(\d{1,9})\b")


@dataclass(slots=True)
class CallerContext:
    business_id: int
    user_type: str  # "ceo" | "employee" | "customer"
    user_id: int
    role: str = "staff"
    branch_id: int | None = None
    permissions: list[str] = field(default_factory=list)
    customer_phone: str | None = None


def load_tools_schema() -> dict[str, dict[str, Any]]:
    raw = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    return {t["name"]: t["parameters"] for t in raw.get("tools", [])}


def check_input_guardrails(text: str, caller: CallerContext | None = None) -> None:
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Message cannot be empty.")
    if len(cleaned) > 4000:
        raise ValueError("Message exceeds 4000 character limit.")
    for pat in _INJECTION_PATTERNS:
        if pat.search(cleaned):
            raise ValueError("Request blocked by security guardrails.")
    if caller and caller.user_type != "ceo":
        if _CEO_ONLY_QUERY_RE.search(cleaned):
            raise PermissionError("Blocked by RBAC guardrail: only a CEO can access CEO or cross-branch personal data.")


TOOL_REQUIRED_ENDPOINTS: dict[str, tuple[str, ...]] = {
    "list_branches": ("GET /branches",),
    "list_employees": ("GET /employees",),
    "list_customers": ("GET /customers",),
    "list_tasks": ("GET /tasks",),
    "list_invoices": ("GET /billing/invoices",),
    "list_payment_links": ("GET /payment-links",),
    "list_tickets": ("GET /tickets",),
    "lookup_booking_status": ("GET /stays", "GET /bookings"),
    "verify_payment_status": ("GET /payment-links", "GET /billing/invoices"),
    "check_branch_resources": ("GET /resources",),
    "get_branch_history": ("GET /tasks", "GET /tickets"),
    "manage_branch_layout": (
        "GET /branches/{branch_id}/layout",
        "GET /rooms",
        "GET /floors",
        "GET /branches",
    ),
    "create_branch": ("POST /branches",),
    "add_rooms": (
        "POST /rooms",
        "POST /rooms/bulk",
        "POST /floors",
        "GET /floors",
    ),
    "raise_ticket": ("POST /tickets",),
}


_CUSTOMER_TOOLS = (
    "lookup_booking_status",
    "verify_payment_status",
    "check_branch_resources",
    "search_documents",
    "get_parent_context",
)


def tool_is_permitted(caller: CallerContext, tool_name: str) -> bool:
    """True only when the caller's endpoint permissions allow this tool."""
    if caller.user_type == "ceo":
        return True
    if caller.user_type == "customer":
        return tool_name in _CUSTOMER_TOOLS
    required = TOOL_REQUIRED_ENDPOINTS.get(tool_name)
    if required and "*" not in caller.permissions:
        return any(endpoint_matches(caller.permissions, *ep.split(" ", 1)) for ep in required)
    return True


def check_tool_rbac(caller: CallerContext, tool_name: str) -> None:
    if caller.user_type == "ceo":
        return
    if caller.user_type == "customer":
        if tool_name not in _CUSTOMER_TOOLS:
            raise PermissionError(f"RBAC blocked tool '{tool_name}' for customer.")
        return
    # Employee / Manager / Watchman: verify live DB endpoint permissions before tool execution.
    if not tool_is_permitted(caller, tool_name):
        required = TOOL_REQUIRED_ENDPOINTS.get(tool_name, ())
        raise PermissionError(
            f"RBAC blocked: your role ({caller.role}) lacks endpoint access ({' or '.join(required)})."
        )


def claims_ticket_action(text: str) -> bool:
    """True when the text says a ticket was raised or submitted."""
    return bool(_TICKET_CLAIM_RE.search(text or ""))


def enforce_ticket_truth(answer: str, ticket_results: list[dict[str, Any]] | None = None) -> str:
    """Never let the model say it raised a ticket unless a real ticket tool result exists."""
    if not claims_ticket_action(answer):
        return answer
    evidence = [r for r in (ticket_results or []) if isinstance(r, dict) and r.get("status") == "ticket_raised"]
    if evidence:
        allowed = {str(r.get("ticket_id")) for r in evidence if r.get("ticket_id") is not None}
        mentioned = set(_TICKET_ID_RE.findall(answer))
        if not mentioned or mentioned <= allowed:
            return answer
    return (
        "I did not raise any ticket. No ticket exists from this message. "
        "To raise a real ticket, ask me like this: 'raise a ticket for POST /employees'."
    )


def enforce_payment_truth(answer: str, verified_payment: dict[str, Any] | None) -> str:
    """Hardcoded rule: never let LLM or user claim payment is done unless Razorpay/DB confirms paid."""
    if verified_payment is None:
        if _PAYMENT_CLAIMED_RE.search(answer):
            return "Payment status could not be confirmed in Razorpay/billing records. Please complete payment first."
        return answer
    is_paid = str(verified_payment.get("status", "")).lower() == "paid"
    if not is_paid and _PAYMENT_CLAIMED_RE.search(answer):
        return (
            f"Payment is NOT verified by Razorpay yet (current status: {verified_payment.get('status', 'unpaid')}). "
            "Check-in payment confirmation requires verified settlement."
        )
    return answer


def validate_upload(filename: str, size_bytes: int) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(f"Unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_EXTENSIONS)}")
    if size_bytes <= 0:
        raise ValueError("Uploaded file is empty.")
    if size_bytes > MAX_UPLOAD_BYTES:
        raise ValueError(f"File exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.")
    return ext


def mask_sensitive_output(text: str) -> str:
    return _AADHAAR_RE.sub(lambda m: "•••• •••• " + re.sub(r"\D", "", m.group(0))[-4:], text)


def parse_and_validate_tool_call(raw_output: str) -> dict[str, Any] | None:
    """Strictly parse <tool_call>{...}</tool_call> via regex and validate against tools_schema.json."""
    match = _TOOL_CALL_RE.search(raw_output)
    if not match:
        return None
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Malformed tool JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("Tool call must be a JSON object.")

    name = payload.get("tool")
    args = payload.get("arguments")
    schema_map = load_tools_schema()
    if name not in schema_map:
        raise ValueError(f"Unknown or disallowed tool: {name!r}")
    if not isinstance(args, dict):
        raise ValueError("Tool 'arguments' must be an object.")

    param_schema = schema_map[name]
    props = param_schema.get("properties", {})
    required = param_schema.get("required", [])
    if param_schema.get("additionalProperties") is False:
        extra = set(args.keys()) - set(props.keys())
        if extra:
            raise ValueError(f"Unexpected tool arguments for {name}: {sorted(extra)}")
    for req in required:
        if req not in args or args[req] is None or args[req] == "":
            raise ValueError(f"Missing required argument '{req}' for {name}")
    for k, v in args.items():
        spec = props.get(k, {})
        expected_type = spec.get("type")
        if expected_type == "string":
            if not isinstance(v, str) or len(v) < spec.get("minLength", 0) or len(v) > spec.get("maxLength", 10_000):
                raise ValueError(f"Invalid string argument '{k}'")
        elif expected_type == "integer":
            if not isinstance(v, int) or isinstance(v, bool) or v < spec.get("minimum", -10**9) or v > spec.get("maximum", 10**9):
                raise ValueError(f"Invalid integer argument '{k}'")
        elif expected_type == "array":
            if not isinstance(v, list) or len(v) > spec.get("maxItems", 1000):
                raise ValueError(f"Invalid array argument '{k}'")
            item_spec = spec.get("items", {})
            for item in v:
                if item_spec.get("type") == "string":
                    if not isinstance(item, str) or len(item) > item_spec.get("maxLength", 10_000):
                        raise ValueError(f"Invalid item in array argument '{k}'")
                elif item_spec.get("type") == "integer":
                    if not isinstance(item, int) or isinstance(item, bool):
                        raise ValueError(f"Invalid item in array argument '{k}'")
        elif expected_type == "object":
            if not isinstance(v, dict):
                raise ValueError(f"Invalid object argument '{k}'")
    return {"tool": name, "arguments": args}
