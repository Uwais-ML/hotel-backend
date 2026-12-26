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
  if (open) {
    loadAiAssistant();
    const input = $("ai-chat-input");
    if (input) input.focus();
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
const closeBtn = $("crm-agent-close");
if (closeBtn) closeBtn.addEventListener("click", () => toggleCrmAgent(false));

function appendChatMessage(role, text, statuses = []) {
  const feed = $("ai-chat-feed");
  if (!feed) return;
  const empty = feed.querySelector(".empty");
  if (empty) empty.remove();

  const card = document.createElement("div");
  card.className = "guest-row";
  const who = document.createElement("strong");
  who.textContent = role === "user" ? "You" : "AI Assistant";
  card.append(who);

  if (statuses.length) {
    const st = document.createElement("div");
    st.className = "hint";
    st.textContent = statuses.join(" → ");
    card.append(st);
  }

  const body = document.createElement("div");
  body.textContent = text;
  card.append(body);
  feed.append(card);
  feed.scrollTop = feed.scrollHeight;
}

$("ai-chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("ai-chat-input");
  const query = (input.value || "").trim();
  if (!query) return;
  appendChatMessage("user", query);
  input.value = "";
  try {
    clearMessage();
    const { data } = await api("POST", "/ai/chat", { query });
    appendChatMessage("assistant", data.answer || "No response.", data.statuses || []);
    renderUsage(data.usage);
  } catch (err) {
    appendChatMessage("assistant", err.message, ["Guardrail / error"]);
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
