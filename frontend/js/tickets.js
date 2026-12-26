import { $, actionButton, api, cell, clearMessage, formatWhen, refreshApp, showMessage, store } from "./core.js";

function formatTicketAction(action) {
  return String(action || "").replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function formatTicketPayload(payload) {
  if (!payload || typeof payload !== "object") return "-";
  const entries = Object.entries(payload).filter(([, v]) => v !== null && v !== "");
  if (!entries.length) return "-";
  return entries
    .slice(0, 4)
    .map(([k, v]) => `${k.replace(/_/g, " ")}: ${Array.isArray(v) ? v.length + " selected" : v}`)
    .join(" · ");
}

export async function loadTickets() {
  const container = $("tickets-list");
  try {
    const { data } = await api("GET", "/tickets");
    container.innerHTML = "";
    if (!data.length) {
      container.innerHTML = '<p class="empty">No tickets to show.</p>';
      return;
    }
    const isCeoUser = store.user.user_type === "ceo";
    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th>ID</th><th>Action</th><th>Branch</th><th>Target</th><th>Payload</th><th>Reason</th><th>Expires</th><th>Status</th>" +
      (isCeoUser ? "<th>Actions</th>" : "") + "</tr></thead>";
    const tbody = document.createElement("tbody");
    for (const t of data) {
      const tr = document.createElement("tr");
      tr.append(
        cell(t.id),
        cell(formatTicketAction(t.action)),
        cell(t.branch_id),
        cell(t.target_id),
        cell(formatTicketPayload(t.payload)),
        cell(t.reason),
        cell(t.expires_at ? formatWhen(t.expires_at) : "-")
      );
      const statusTd = document.createElement("td");
      const badge = document.createElement("span");
      badge.className = "badge " + (t.expired ? "declined" : t.status);
      badge.textContent = t.expired ? "expired" : t.status;
      statusTd.append(badge);
      if (t.review_note) statusTd.append(document.createTextNode(" " + t.review_note));
      tr.append(statusTd);
      if (isCeoUser) {
        const td = document.createElement("td");
        td.className = "actions";
        if (t.status === "pending" && !t.expired) {
          td.append(
            actionButton("Accept", "", () => reviewTicket(t, "accept", badge, statusTd, td)),
            actionButton("Decline", "danger", () => reviewTicket(t, "decline", badge, statusTd, td))
          );
        }
        tr.append(td);
      }
      tbody.append(tr);
    }
    table.append(tbody);
    container.append(table);
  } catch (err) {
    container.innerHTML = "";
    showMessage(err.message, "error");
  }
}

async function reviewTicket(ticket, decision, badge, statusTd, actionsTd) {
  const note = window.prompt(
    (decision === "accept" ? "Accept" : "Decline") + " ticket #" + ticket.id + " (optional note):",
    ""
  );
  if (note === null) return;
  const cleanNote = note.trim();
  const nextStatus = decision === "accept" ? "accepted" : "declined";
  if (badge) {
    badge.className = "badge " + nextStatus;
    badge.textContent = nextStatus;
  }
  if (statusTd && cleanNote) {
    statusTd.append(document.createTextNode(" " + cleanNote));
  }
  if (actionsTd) actionsTd.innerHTML = "";
  showMessage("Ticket #" + ticket.id + " " + nextStatus + ".", "ok");
  try {
    await api("POST", "/tickets/" + ticket.id + "/" + decision, cleanNote ? { note: cleanNote } : {});
    refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
    await loadTickets();
  }
}
