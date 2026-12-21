import { $, actionButton, cell, formatWhen, showMessage, api } from "./core.js";

export async function loadNotifications() {
  const container = $("notifications-list");
  try {
    const { data } = await api("GET", "/notifications");
    const unread = data.filter((n) => !n.is_read).length;
    $("notifications-count").textContent = unread ? "(" + unread + " unread)" : "";
    const navBadge = $("nav-unread");
    navBadge.textContent = String(unread);
    navBadge.classList.toggle("hidden", unread === 0);
    container.innerHTML = "";
    if (!data.length) {
      container.innerHTML = '<p class="empty">No notifications yet. Task updates will show here.</p>';
      return;
    }
    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th>When</th><th>Message</th><th>Action</th></tr></thead>";
    const tbody = document.createElement("tbody");
    for (const n of data.slice(0, 30)) {
      const tr = document.createElement("tr");
      if (!n.is_read) tr.className = "unread";
      const msgTd = document.createElement("td");
      msgTd.textContent = n.message;
      if (!n.is_read) {
        const badge = document.createElement("span");
        badge.className = "badge pending";
        badge.textContent = "New";
        msgTd.append(" ", badge);
      }
      tr.append(cell(formatWhen(n.created_at)), msgTd);
      const td = document.createElement("td");
      td.className = "actions";
      if (!n.is_read) td.append(actionButton("Mark read", "", () => markNotificationRead(n)));
      tr.append(td);
      tbody.append(tr);
    }
    table.append(tbody);
    container.append(table);
  } catch (err) {
    container.innerHTML = "";
    showMessage(err.message, "error");
  }
}

async function markNotificationRead(notification) {
  try {
    await api("POST", "/notifications/" + notification.id + "/read");
    await loadNotifications();
  } catch (err) {
    showMessage(err.message, "error");
  }
}
