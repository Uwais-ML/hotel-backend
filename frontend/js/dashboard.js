// Dashboard: one-page summary with links to the other pages.

import { $, api, el, hasAnyPermission, isCeo, showMessage, store, todayString } from "./core.js";

function statCard(value, label, href) {
  const card = el("a", "stat-card");
  card.href = href;
  card.append(el("div", "stat-value", String(value)), el("div", "stat-label", label));
  return card;
}

async function tryGet(path) {
  try {
    return (await api("GET", path)).data;
  } catch {
    return null;
  }
}

export async function loadDashboard() {
  const container = $("dashboard-stats");
  container.innerHTML = "";
  try {
    const branches = hasAnyPermission("GET /branches") ? await tryGet("/branches") : null;
    const rooms = hasAnyPermission("GET /rooms") ? await tryGet("/rooms") : null;
    const stays = hasAnyPermission("GET /stays") ? await tryGet("/stays") : null;
    const tasks = hasAnyPermission("GET /tasks") ? await tryGet("/tasks") : null;

    if (branches) {
      container.append(statCard(branches.length, "Branches", "#/branches"));
    }
    if (rooms) {
      container.append(statCard(rooms.length, "Rooms", "#/rooms"));
      let availableToday = 0;
      const checkIn = todayString(0);
      const checkOut = todayString(1);
      const branchList = branches || [];
      for (const branch of branchList) {
        const data = await tryGet(
          "/availability?branch_id=" + branch.id +
            "&check_in_date=" + checkIn + "&check_out_date=" + checkOut
        );
        if (data && typeof data.available_count === "number") {
          availableToday += data.available_count;
        }
      }
      if (branchList.length) {
        container.append(statCard(availableToday, "Free rooms today", "#/rooms"));
      }
    }
    if (stays) {
      const arrivals = stays.filter((s) => s.can_check_in || s.status === "check_in_pending").length;
      const departures = stays.filter((s) => s.can_check_out || s.status === "check_out_pending").length;
      container.append(
        statCard(arrivals, "Arrivals to handle", "#/stays"),
        statCard(departures, "Departures to handle", "#/stays")
      );
    }
    if (tasks) {
      const waitingTasks = tasks.filter((t) => t.can_review || t.can_submit).length;
      container.append(statCard(waitingTasks, "Tasks that need you", "#/tasks"));
    }

    const tickets = await tryGet("/tickets");
    if (tickets) {
      const pending = tickets.filter((t) => t.status === "pending" && !t.expired).length;
      container.append(
        statCard(pending, isCeo() ? "Tickets waiting for CEO" : "My pending tickets", "#/tickets")
      );
    }
    if (branches && !store.branches.length && !branches.length) {
      showMessage("Start here: create a branch on the Branches page, then add rooms.", "info");
    }
  } catch (err) {
    showMessage(err.message, "error");
  }
}
