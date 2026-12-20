// App start: loads data after login and wires module refresh handlers.

import { $, clearMessage, isCeo, setRefreshHandler, setUnauthorizedHandler, store } from "./core.js";
import { logout, startAuth } from "./auth.js";
import { loadBranches } from "./branches.js";
import { loadEmployees } from "./employees.js";
import { loadCustomers } from "./customers.js";
import { loadStays } from "./stays.js";
import { loadLayout } from "./layout.js";
import { loadAvailability } from "./availability.js";
import { loadBookings } from "./bookings.js";
import { loadNotifications } from "./notifications.js";
import { loadTasks } from "./tasks.js";
import { loadTickets } from "./tickets.js";

async function refreshAll() {
  await loadBranches();
  const canManage = isCeo() || (store.user && store.user.role === "manager");
  $("employees-card").classList.toggle("hidden", !canManage);
  $("tickets-card").classList.toggle("hidden", !canManage);
  if (canManage) {
    await loadEmployees();
  } else {
    store.employeesCache = [];
    $("employees-list").innerHTML = "";
  }
  await Promise.all([
    loadLayout(),
    loadAvailability(),
    loadBookings(),
    loadStays(),
    loadCustomers(),
    loadTasks(),
    loadNotifications(),
    canManage ? loadTickets() : Promise.resolve(),
  ]);
}

$("refresh-btn").addEventListener("click", () => {
  clearMessage();
  refreshAll();
});

setRefreshHandler(refreshAll);
setUnauthorizedHandler(logout);
startAuth();
