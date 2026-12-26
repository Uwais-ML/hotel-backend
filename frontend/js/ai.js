// AI Assistant & Knowledge Base Upload (Agentic RAG + 2M Token Metering).

import { $, api, clearMessage, getToken, isCeo, showMessage } from "./core.js";

function renderUsage(u) {
  const el = $("ai-usage-summary");
  if (!el || !u) return;
  el.textContent =
    `Plan: INR ${u.base_plan_inr}/mo (2,000,000 free tokens) · Used: ${u.tokens_used.toLocaleString()} · Remaining: ${u.free_remaining.toLocaleString()}` +
    (u.overage_tokens > 0 ? ` · Overage: INR ${u.overage_charge_inr}` : "");
}

export function toggleCrmAgent(forceOpen) {
  const win = $("crm-agent-widget");
  if (!win) return;
  const open = typeof forceOpen === "boolean" ? forceOpen : win.classList.contains("hidden");
  win.classList.toggle("hidden", !open);
  if (!open) {
    win.classList.remove("expanded");
    document.body.classList.remove("agent-expanded");
  } else {
    loadAiAssistant();
    const input = $("ai-chat-input");
    if (input) input.focus();
  }
}

function toggleCrmAgentExpand() {
  const win = $("crm-agent-widget");
  const btn = $("crm-agent-expand");
  if (!win) return;
  const expanded = !win.classList.contains("expanded");
  win.classList.toggle("expanded", expanded);
  document.body.classList.toggle("agent-expanded", expanded);
  if (btn) {
    btn.textContent = expanded ? "⤡" : "⤢";
    btn.title = expanded ? "Restore compact window" : "Expand to half screen";
  }
}

export async function loadAiAssistant() {
  try {
    const { data } = await api("GET", "/ai/usage");
    renderUsage(data);
  } catch {
    // Usage is optional if user lacks GET /ai/usage.
  }
  const updateOpt = $("ai-doc-mode-update");
  if (updateOpt) updateOpt.disabled = !isCeo();
}

const fab = $("crm-agent-fab");
if (fab) fab.addEventListener("click", () => toggleCrmAgent());
const expandBtn = $("crm-agent-expand");
if (expandBtn) expandBtn.addEventListener("click", toggleCrmAgentExpand);
const closeBtn = $("crm-agent-close");
if (closeBtn) closeBtn.addEventListener("click", () => toggleCrmAgent(false));
const suggestions = $("ai-suggestions");
if (suggestions) {
  suggestions.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-prompt]");
    if (!btn) return;
    const input = $("ai-chat-input");
    const form = $("ai-chat-form");
    if (!input || !form) return;
    input.value = btn.dataset.prompt || "";
    if (form.requestSubmit) form.requestSubmit();
    else form.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
  });
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function formatAgentText(text) {
  let html = escapeHtml(text);
  html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
  html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/^[-*]\s+(.+)$/gm, "<li>$1</li>");
  html = html.replace(/(<li>.*<\/li>)/gs, "<ul>$1</ul>");
  html = html.replace(/\n/g, "<br>");
  return html;
}

function appendChatMessage(role, text, statuses = []) {
  const feed = $("ai-chat-feed");
  if (!feed) return;
  const empty = feed.querySelector(".empty");
  if (empty) empty.remove();

  const card = document.createElement("div");
  card.className = "agent-msg " + (role === "user" ? "user" : "assistant");
  const who = document.createElement("div");
  who.className = "agent-msg-role";
  who.textContent = role === "user" ? "You" : "CRM Agent";
  card.append(who);

  if (statuses.length) {
    const st = document.createElement("div");
    st.className = "agent-msg-status";
    st.textContent = statuses.join(" → ");
    card.append(st);
  }

  const body = document.createElement("div");
  body.className = "agent-msg-body";
  body.innerHTML = formatAgentText(text);
  card.append(body);
  feed.append(card);
  feed.scrollTop = feed.scrollHeight;
}

$("ai-chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("ai-chat-input");
  const query = (input.value || "").trim();
  if (!query) return;
  if (suggestions) suggestions.classList.add("hidden");
  appendChatMessage("user", query);
  input.value = "";

  const feed = $("ai-chat-feed");
  const card = document.createElement("div");
  card.className = "agent-msg assistant";
  const who = document.createElement("div");
  who.className = "agent-msg-role";
  who.textContent = "CRM Agent";
  const st = document.createElement("div");
  st.className = "agent-msg-status";
  st.textContent = "Agent is starting...";
  const body = document.createElement("div");
  body.className = "agent-msg-body";
  card.append(who, st, body);
  feed.append(card);
  feed.scrollTop = feed.scrollHeight;

  let fullText = "";
  const statuses = [];
  try {
    clearMessage();
    const res = await fetch("/ai/chat/stream", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + getToken(),
      },
      body: JSON.stringify({ query }),
    });
    if (!res.ok || !res.body) {
      throw new Error("Stream failed (" + res.status + ")");
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const parts = buf.split("\n\n");
      buf = parts.pop() || "";
      for (const chunk of parts) {
        const line = chunk.trim();
        if (!line.startsWith("data:")) continue;
        const ev = JSON.parse(line.slice(5).trim());
        if (ev.type === "status") {
          statuses.push(ev.text);
          st.textContent = statuses.join(" → ");
        } else if (ev.type === "token") {
          fullText += ev.text;
          body.innerHTML = formatAgentText(fullText);
          feed.scrollTop = feed.scrollHeight;
        } else if (ev.type === "done" && ev.usage) {
          renderUsage(ev.usage);
        } else if (ev.type === "error") {
          throw new Error(ev.text);
        }
      }
    }
  } catch (err) {
    st.textContent = "Guardrail / error";
    body.innerHTML = formatAgentText(err.message);
    showMessage(err.message, "error");
  }
});

$("ai-doc-upload-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  const file = f.elements.file.files && f.elements.file.files[0];
  if (!file) {
    showMessage("Choose a file first.", "error");
    return;
  }
  const formData = new FormData();
  formData.append("file", file);
  formData.append("mode", f.elements.mode.value);
  if (f.elements.parent_doc_id.value.trim()) {
    formData.append("parent_doc_id", f.elements.parent_doc_id.value.trim());
  }
  try {
    clearMessage();
    const res = await fetch("/ai/documents", {
      method: "POST",
      headers: { Authorization: "Bearer " + getToken() },
      body: formData,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Upload failed");
    const statusBox = $("ai-doc-status");
    statusBox.textContent =
      data.status === "duplicate"
        ? `Duplicate skipped: ${data.message} (Doc ${data.doc_id})`
        : data.status === "updated"
          ? `Updated ${data.updated_chunks} changed chunk(s), kept ${data.kept_chunks} unchanged (Doc ${data.doc_id}).`
          : `Indexed ${data.parents} parent(s) / ${data.added_chunks} child chunk(s) (Doc ${data.doc_id}).`;
    showMessage("Document processed.", "ok");
    f.reset();
  } catch (err) {
    showMessage(err.message, "error");
  }
});
