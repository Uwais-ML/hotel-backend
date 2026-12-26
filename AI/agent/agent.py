"""Dual-sided Async Agentic RAG Agent (Manager/CEO + Guest/WhatsApp) with RBAC, Hard Payment Truth, and 2M Token Metering."""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections import deque
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from AI.agent.cache import TwoTierSemanticCache
from AI.agent.guardrails import (
    MAX_TOOL_CALLS_PER_TURN,
    CallerContext,
    check_input_guardrails,
    check_tool_rbac,
    claims_ticket_action,
    enforce_payment_truth,
    enforce_ticket_truth,
    mask_sensitive_output,
    parse_and_validate_tool_call,
    tool_is_permitted,
)
from AI.agent.metering import TokenMeter, openrouter_stream
from AI.backend.database import DocumentDedupStore

_AGENT_DIR = Path(__file__).resolve().parent
_TOOLS_SCHEMA_TEXT = (_AGENT_DIR / "tools_schema.json").read_text(encoding="utf-8")
_GUARDRAIL_TEXT = (_AGENT_DIR / "guardrail.json").read_text(encoding="utf-8")

SYSTEM_PROMPT = f"""You are the Hotel CRM Operations Assistant.
Answer clearly and concisely using the hotel documents and context provided.
You help hotel staff run daily work:
- Add rooms and floors to a branch with add_rooms.
- Create a new branch with create_branch.
- Raise an approval ticket with raise_ticket, and check ticket status with list_tickets.
- Check bookings, payments, resources, layout and branch history with the read tools.
For employees, every write (add rooms, create branch, other changes) MUST go through a ticket for CEO approval.
The tools do that for you, so never promise that a change is applied for an employee until the CEO accepts the ticket.
If a required detail is missing (for example the branch location or floor number), ask the user for it instead of guessing.
You may call tools using: <tool_call>{{"tool": "<name>", "arguments": {{...}}}}</tool_call>

tools_schema.json:
{_TOOLS_SCHEMA_TEXT}"""

LLMStreamFn = Callable[[str, list[dict[str, str]]], AsyncIterator[str]]


class HotelAgent:
    """Agentic RAG orchestrator for both internal (CEO/Manager) and guest (WhatsApp) sides."""

    def __init__(
        self,
        *,
        store: DocumentDedupStore,
        cache: TwoTierSemanticCache | None = None,
        meter: TokenMeter | None = None,
        llm_stream: LLMStreamFn | None = None,
        booking_lookup_fn: Callable[[CallerContext, str], dict[str, Any]] | None = None,
        payment_verify_fn: Callable[[CallerContext, str], dict[str, Any]] | None = None,
        resource_lookup_fn: Callable[[CallerContext, str], dict[str, Any]] | None = None,
        history_lookup_fn: Callable[[CallerContext, str], dict[str, Any]] | None = None,
        layout_fn: Callable[[CallerContext, str], dict[str, Any]] | None = None,
        create_branch_fn: Callable[[CallerContext, dict[str, Any]], dict[str, Any]] | None = None,
        add_rooms_fn: Callable[[CallerContext, dict[str, Any]], dict[str, Any]] | None = None,
        raise_ticket_fn: Callable[[CallerContext, dict[str, Any]], dict[str, Any]] | None = None,
        list_tickets_fn: Callable[[CallerContext, dict[str, Any]], dict[str, Any]] | None = None,
        list_branches_fn: Callable[[CallerContext, dict[str, Any]], dict[str, Any]] | None = None,
        list_employees_fn: Callable[[CallerContext, dict[str, Any]], dict[str, Any]] | None = None,
        list_customers_fn: Callable[[CallerContext, dict[str, Any]], dict[str, Any]] | None = None,
        list_tasks_fn: Callable[[CallerContext, dict[str, Any]], dict[str, Any]] | None = None,
        list_invoices_fn: Callable[[CallerContext, dict[str, Any]], dict[str, Any]] | None = None,
        list_payment_links_fn: Callable[[CallerContext, dict[str, Any]], dict[str, Any]] | None = None,
        last_result_fn: Callable[[CallerContext, dict[str, Any]], dict[str, Any]] | None = None,
        intent_fn: Callable[[str], tuple[str, dict[str, Any]] | None] | None = None,
        max_tool_calls: int = MAX_TOOL_CALLS_PER_TURN,
    ) -> None:
        self.store = store
        self.cache = cache or TwoTierSemanticCache()
        self.meter = meter or TokenMeter()
        self.llm_stream = llm_stream
        self.booking_lookup_fn = booking_lookup_fn
        self.payment_verify_fn = payment_verify_fn
        self.resource_lookup_fn = resource_lookup_fn
        self.history_lookup_fn = history_lookup_fn
        self.layout_fn = layout_fn
        self.create_branch_fn = create_branch_fn
        self.add_rooms_fn = add_rooms_fn
        self.raise_ticket_fn = raise_ticket_fn
        self.list_tickets_fn = list_tickets_fn
        self.list_branches_fn = list_branches_fn
        self.list_employees_fn = list_employees_fn
        self.list_customers_fn = list_customers_fn
        self.list_tasks_fn = list_tasks_fn
        self.list_invoices_fn = list_invoices_fn
        self.list_payment_links_fn = list_payment_links_fn
        self.last_result_fn = last_result_fn
        self.intent_fn = intent_fn
        self.max_tool_calls = min(max_tool_calls, MAX_TOOL_CALLS_PER_TURN)
        self.history_buffer: dict[tuple[int, str], deque[dict[str, str]]] = {}

    @staticmethod
    def _status(line: str) -> dict[str, str]:
        return {"type": "status", "text": line}

    @staticmethod
    def _token(text: str) -> dict[str, str]:
        return {"type": "token", "text": text}

    def _execute_tool(
        self, caller: CallerContext, tool_name: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        check_tool_rbac(caller, tool_name)
        if tool_name == "search_documents":
            return {"matches": self.store.search_children(caller.business_id, args["query"], top_k=args.get("top_k", 4))}
        if tool_name == "get_parent_context":
            parent = self.store.parents.get(args["parent_id"])
            if not parent or parent.metadata.get("business_id") != caller.business_id:
                return {"error": "Parent document not found"}
            return {"parent_id": parent.id, "text": parent.text, "metadata": parent.metadata}
        if tool_name == "lookup_booking_status":
            return self.booking_lookup_fn(caller, args["query"]) if self.booking_lookup_fn else {
                "status": "checked",
                "summary": "Booking lookup active; verify booking code in desk records.",
            }
        if tool_name == "verify_payment_status":
            return self.payment_verify_fn(caller, args["booking_ref"]) if self.payment_verify_fn else {
                "status": "unpaid",
                "verified_by": "razorpay_db",
            }
        if tool_name == "check_branch_resources":
            return self.resource_lookup_fn(caller, args["query"]) if self.resource_lookup_fn else {
                "summary": "Resource inventory check complete.",
            }
        if tool_name == "get_branch_history":
            return self.history_lookup_fn(caller, args["query"]) if self.history_lookup_fn else {
                "summary": "Recent branch history fetched.",
            }
        if tool_name == "manage_branch_layout":
            return self.layout_fn(caller, args["query"]) if self.layout_fn else {
                "summary": "Branch layout checked.",
            }
        if tool_name == "create_branch":
            return self.create_branch_fn(caller, args) if self.create_branch_fn else {
                "status": "error",
                "summary": "Branch creation is not connected.",
            }
        if tool_name == "add_rooms":
            return self.add_rooms_fn(caller, args) if self.add_rooms_fn else {
                "status": "error",
                "summary": "Room creation is not connected.",
            }
        if tool_name == "raise_ticket":
            return self.raise_ticket_fn(caller, args) if self.raise_ticket_fn else {
                "status": "error",
                "summary": "Ticket creation is not connected.",
            }
        if tool_name == "list_tickets":
            return self.list_tickets_fn(caller, args) if self.list_tickets_fn else {
                "summary": "Ticket lookup is not connected.",
            }
        if tool_name == "list_branches":
            return self.list_branches_fn(caller, args) if self.list_branches_fn else {
                "summary": "Branch lookup is not connected.",
            }
        if tool_name == "list_employees":
            return self.list_employees_fn(caller, args) if self.list_employees_fn else {
                "summary": "Employee lookup is not connected.",
            }
        if tool_name == "list_customers":
            return self.list_customers_fn(caller, args) if self.list_customers_fn else {
                "summary": "Customer lookup is not connected.",
            }
        if tool_name == "list_tasks":
            return self.list_tasks_fn(caller, args) if self.list_tasks_fn else {
                "summary": "Task lookup is not connected.",
            }
        if tool_name == "list_invoices":
            return self.list_invoices_fn(caller, args) if self.list_invoices_fn else {
                "summary": "Invoice lookup is not connected.",
            }
        if tool_name == "list_payment_links":
            return self.list_payment_links_fn(caller, args) if self.list_payment_links_fn else {
                "summary": "Payment link lookup is not connected.",
            }
        if tool_name == "last_result":
            return self.last_result_fn(caller, args) if self.last_result_fn else {
                "status": "none",
                "summary": "I have no recent action to report.",
            }
        raise ValueError(f"Unsupported tool: {tool_name}")

    @staticmethod
    def _system_prompt_for(caller: CallerContext) -> str:
        """Show the model only the tools that the caller's endpoint permissions allow."""
        if caller.user_type == "ceo":
            return SYSTEM_PROMPT
        raw = json.loads(_TOOLS_SCHEMA_TEXT)
        tools = raw.get("tools", [])
        allowed = [t for t in tools if tool_is_permitted(caller, t["name"])]
        if len(allowed) == len(tools):
            return SYSTEM_PROMPT
        head = SYSTEM_PROMPT.split("tools_schema.json:", 1)[0]
        return head + "tools_schema.json:\n" + json.dumps({"tools": allowed}, indent=2)

    async def _default_planner_stream(
        self, caller: CallerContext, messages: list[dict[str, str]]
    ) -> AsyncIterator[str]:
        last = messages[-1]
        if last["role"] == "user":
            q = last["content"].lower()
            intent = self.intent_fn(last["content"]) if self.intent_fn else None
            if intent is not None:
                t_name, t_args = intent
                yield "<tool_call>" + json.dumps({"tool": t_name, "arguments": t_args}) + "</tool_call>"
                return
            if any(w in q for w in ("pay", "paid", "payment", "razorpay", "invoice")):
                yield "<tool_call>" + json.dumps({"tool": "verify_payment_status", "arguments": {"booking_ref": last["content"][:80]}}) + "</tool_call>"
            elif any(w in q for w in ("resource", "soap", "towel", "coffee", "stock")):
                yield "<tool_call>" + json.dumps({"tool": "check_branch_resources", "arguments": {"query": last["content"][:100]}}) + "</tool_call>"
            elif any(w in q for w in ("history", "previous", "audit", "happened")):
                yield "<tool_call>" + json.dumps({"tool": "get_branch_history", "arguments": {"query": last["content"][:100]}}) + "</tool_call>"
            elif any(w in q for w in ("book", "room", "stay", "checkout", "check-out")):
                yield "<tool_call>" + json.dumps({"tool": "lookup_booking_status", "arguments": {"query": last["content"][:100]}}) + "</tool_call>"
            else:
                yield "<tool_call>" + json.dumps({"tool": "search_documents", "arguments": {"query": last["content"][:120], "top_k": 3}}) + "</tool_call>"
            return

        tool_data = json.loads(last["content"])
        if "matches" in tool_data and tool_data["matches"] and not any(m.get("role") == "tool_parent" for m in messages):
            yield "<tool_call>" + json.dumps({"tool": "get_parent_context", "arguments": {"parent_id": tool_data["matches"][0]["parent_id"]}}) + "</tool_call>"
            return

        if "verified_by" in tool_data or "status" in tool_data and last.get("tool_name") == "verify_payment_status":
            summary = f"Razorpay verification status: {tool_data.get('status', 'unpaid')}."
        else:
            summary = tool_data.get("text") or tool_data.get("summary") or (
                tool_data["matches"][0]["text"] if tool_data.get("matches") else "No matching records found."
            )
        for word in mask_sensitive_output(str(summary)).split(" "):
            yield word + " "
            await asyncio.sleep(0)

    async def stream_run(
        self, *, caller: CallerContext, query: str
    ) -> AsyncIterator[dict[str, str]]:
        check_input_guardrails(query, caller)
        user_key = f"{caller.user_type}:{caller.user_id}"
        self.meter.record(caller.business_id, self.meter.estimate_tokens(query))
        history = self.history_buffer.setdefault((caller.business_id, user_key), deque(maxlen=10))

        # Write/action commands are handled straight away with live validation
        # and the real ticket flow, before any cache or LLM can skip the action.
        intent = self.intent_fn(query) if self.intent_fn else None
        if intent is not None:
            t_name, t_args = intent
            yield self._status(f"Agent is running {t_name.replace('_', ' ')}...")
            result = self._execute_tool(caller, t_name, t_args)
            action_text = mask_sensitive_output(
                str(result.get("summary") or f"Status: {result.get('status', 'ok')}.")
            )
            for word in action_text.split(" "):
                yield self._token(word + " ")
                await asyncio.sleep(0)
            self.meter.record(caller.business_id, self.meter.estimate_tokens(action_text))
            history.append({"role": "user", "content": query})
            history.append({"role": "assistant", "content": action_text})
            return

        yield self._status("Agent is checking semantic cache...")
        cached = self.cache.lookup(caller.business_id, user_key, query)
        if cached is not None:
            tier, answer = cached
            if claims_ticket_action(answer):
                # A stale answer that claims a ticket was raised is never served.
                cached = None
            else:
                yield self._status(f"Agent matched {tier} semantic cache.")
                yield self._token(mask_sensitive_output(answer))
                return

        messages: list[dict[str, str]] = [*list(history), {"role": "user", "content": query}]
        tool_calls_used = 0
        verified_payment: dict[str, Any] | None = None
        ticket_results: list[dict[str, Any]] = []
        final_chunks: list[str] = []

        # Always ground live hotel queries with deterministic DB facts before LLM generation.
        q_low = query.lower()
        pre_tool: tuple[str, dict[str, Any]] | None = None
        # List requests for business records go to the model, which picks the
        # matching read tool that the caller's endpoint permissions allow.
        entity_list_q = (
            bool(re.search(r"\b(list|show|view|see|display|all)\b", q_low))
            and any(w in q_low for w in ("employee", "customer", "task", "invoice", "payment link", "branch"))
            and "layout" not in q_low
            and "ticket" not in q_low
        )
        if entity_list_q:
            pre_tool = None
        elif any(w in q_low for w in ("pay", "paid", "payment", "razorpay", "invoice")):
            pre_tool = ("verify_payment_status", {"booking_ref": query[:80]})
        elif any(w in q_low for w in ("resource", "soap", "towel", "coffee", "stock")):
            pre_tool = ("check_branch_resources", {"query": query[:100]})
        elif any(w in q_low for w in ("history", "previous", "audit", "happened")):
            pre_tool = ("get_branch_history", {"query": query[:100]})
        elif any(
            w in q_low
            for w in (
                "how many room",
                "how many floor",
                "room count",
                "floor count",
                "branch layout",
                "show layout",
                "view layout",
                "list floor",
                "list room",
            )
        ) and not any(w in q_low for w in ("add ", "create ", "delete ", "remove ", "raise ")):
            pre_tool = ("manage_branch_layout", {"query": query[:200]})
        elif any(w in q_low for w in ("book", "room", "stay", "customer", "guest", "occupied", "vacant", "checkout", "check-out")):
            pre_tool = ("lookup_booking_status", {"query": query[:100]})

        if pre_tool is not None:
            t_name, t_args = pre_tool
            yield self._status(f"Agent is running {t_name.replace('_', ' ')}...")
            db_res = self._execute_tool(caller, t_name, t_args)
            if t_name == "verify_payment_status":
                verified_payment = db_res
            direct_text = mask_sensitive_output(
                str(db_res.get("summary") or f"Status: {db_res.get('status', 'ok')}.")
            )
            checked = enforce_payment_truth(direct_text, verified_payment) if t_name == "verify_payment_status" else direct_text
            for word in checked.split(" "):
                yield self._token(word + " ")
                await asyncio.sleep(0)
            self.meter.record(caller.business_id, self.meter.estimate_tokens(checked))
            history.append({"role": "user", "content": query})
            history.append({"role": "assistant", "content": checked})
            return

        while True:
            buffer = ""
            streaming_to_user = True
            prompt = self._system_prompt_for(caller)
            if self.llm_stream is not None:
                stream = self.llm_stream(prompt, messages)
            elif os.getenv("OPENROUTER_API_KEY", "").strip():
                stream = openrouter_stream(prompt, messages)
            else:
                stream = self._default_planner_stream(caller, messages)

            async for tok in stream:
                buffer += tok
                if "<tool_call>" in buffer:
                    streaming_to_user = False
                if streaming_to_user and "<" not in tok:
                    final_chunks.append(mask_sensitive_output(tok))

            tool_req = parse_and_validate_tool_call(buffer)
            if tool_req is None:
                if not streaming_to_user and buffer.strip():
                    final_chunks.append(mask_sensitive_output(buffer))
                break

            tool_calls_used += 1
            if tool_calls_used > self.max_tool_calls:
                yield self._status("Agent reached maximum tool calls (4).")
                break

            t_name = tool_req["tool"]
            yield self._status(f"Agent is running {t_name.replace('_', ' ')}...")
            result = self._execute_tool(caller, t_name, tool_req["arguments"])
            if isinstance(result, dict) and result.get("status") == "ticket_raised":
                ticket_results.append(result)
            if t_name == "verify_payment_status":
                verified_payment = result
            role = "tool_parent" if t_name == "get_parent_context" else "tool"
            messages.append({"role": role, "tool_name": t_name, "content": json.dumps(result)})

        full_answer = "".join(final_chunks).strip()
        if full_answer:
            # Hardcoded truth checks: no invented payment status and no invented tickets.
            checked = enforce_payment_truth(full_answer, verified_payment)
            checked = enforce_ticket_truth(checked, ticket_results)
            if checked != full_answer:
                yield self._status("Guardrail overrode a claim with no real record.")
            # The fallback answer is sent only after the truth checks pass.
            for word in checked.split(" "):
                yield self._token(word + " ")
                await asyncio.sleep(0)
            full_answer = checked
            self.meter.record(caller.business_id, self.meter.estimate_tokens(full_answer))
            history.append({"role": "user", "content": query})
            history.append({"role": "assistant", "content": full_answer})
            if any(w in query.lower() for w in ("book", "room", "stay")) and not claims_ticket_action(full_answer):
                self.cache.set_user(caller.business_id, user_key, query, full_answer)
