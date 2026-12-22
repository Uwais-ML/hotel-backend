// App start: sidebar routes, one page at a time, and data refresh handlers.

import {
  $,
  canManage,
  clearMessage,
  hasAnyPermission,
  isCeo,
  setRefreshHandler,
  setUnauthorizedHandler,
  showMessage,
  store,
} from "./core.js";
import { logout, startAuth } from "./auth.js";
import { loadBranches } from "./branches.js";
import { loadEmployees } from "./employees.js";
import { loadCustomers } from "./customers.js";
import { loadStays } from "./stays.js";
import { loadRooms, showRoomDetail } from "./layout.js";
import { loadResources } from "./resources.js";
import { loadAvailability } from "./availability.js";
import { loadBookings } from "./bookings.js";
import { loadNotifications } from "./notifications.js";
import { loadTasks } from "./tasks.js";
import { loadTickets } from "./tickets.js";
import { loadDashboard } from "./dashboard.js";

const PAGE_TITLES = {
  dashboard: "Dashboard",
  branches: "Branches",
  rooms: "Rooms",
  room: "Room details",
  resources: "Resources",
  "new-booking": "New booking",
  bookings: "Bookings",
  stays: "Stays",
  customers: "Customers",
  employees: "Employees",
  tasks: "Tasks",
  tickets: "Tickets",
  notifications: "Notifications",
};

const PAGE_LOADERS = {
  dashboard: () => loadDashboard(),
  branches: () => loadBranches(),
  rooms: () => loadRooms(),
  room: (id) => showRoomDetail(id),
  resources: () => loadResources(),
  "new-booking": () => loadAvailability(),
  bookings: () => loadBookings(),
  stays: () => loadStays(),
  customers: () => loadCustomers(),
  employees: () => loadEmployees(),
  tasks: () => loadTasks(),
  tickets: () => loadTickets(),
  notifications: () => loadNotifications(),
};

// Pages need at least one of these endpoint permissions. Dashboard, tickets
// and notifications are always open.
const PAGE_PERMISSIONS = {
  branches: ["GET /branches"],
  rooms: ["GET /branches/{branch_id}/layout", "GET /rooms"],
  resources: ["GET /resources"],
  "new-booking": ["GET /availability"],
  bookings: ["GET /bookings"],
  stays: ["GET /stays"],
  customers: ["GET /customers"],
  employees: ["GET /employees", "POST /employees", "GET /employees/{employee_id}"],
  tasks: ["GET /tasks"],
};

function canSeePage(name) {
  if (isCeo()) return true;
  const needed = PAGE_PERMISSIONS[name];
  if (!needed) return true;
  return hasAnyPermission(...needed);
}

function parseHash() {
  const raw = (location.hash || "#/dashboard").replace(/^#\/?/, "");
  const [name, id] = raw.split("/");
  return { name: name || "dashboard", id };
}

function applyRoleVisibility() {
  document.querySelectorAll("#main-nav a[data-page]").forEach((link) => {
    link.classList.toggle("hidden", !canSeePage(link.dataset.page));
  });
  document.querySelectorAll("[data-ceo]").forEach((node) => {
    node.classList.toggle("hidden", !isCeo());
  });
}

let routeQueue = Promise.resolve();

function queueRoute() {
  routeQueue = routeQueue.then(() => showCurrentPage()).catch(() => {});
  return routeQueue;
}

async function showCurrentPage() {
  if (!store.user) return;
  let { name, id } = parseHash();
  if (!PAGE_LOADERS[name]) {
    name = "dashboard";
  }
  if (name !== "room" && !canSeePage(name)) {
    name = "dashboard";
    history.replaceState(null, "", "#/dashboard");
  }
  if (name === "room" && !id) {
    name = "rooms";
  }
  document.querySelectorAll(".page").forEach((page) => {
    page.classList.toggle("hidden", page.id !== "page-" + name);
  });
  const navPage = name === "room" ? "rooms" : name;
  document.querySelectorAll("#main-nav a").forEach((link) => {
    link.classList.toggle("active", link.dataset.page === navPage);
  });
  $("page-title").textContent = PAGE_TITLES[name] || "Hotel CRM";
  try {
    await PAGE_LOADERS[name](id);
  } catch (err) {
    showMessage(err.message, "error");
  }
}

async function refreshAll() {
  if (!store.user) return;
  applyRoleVisibility();
  if (hasAnyPermission("GET /branches")) {
    await loadBranches();
  } else {
    store.branches = [];
  }
  if (canManage()) {
    await loadEmployees();
  } else {
    store.employeesCache = [];
  }
  await loadNotifications();
  await queueRoute();
}

document.addEventListener("click", (event) => {
  const link = event.target.closest && event.target.closest("#main-nav a");
  if (link) clearMessage();
});

window.addEventListener("hashchange", () => {
  clearMessage();
  queueRoute();
});

$("refresh-btn").addEventListener("click", () => {
  clearMessage();
  refreshAll();
});

setRefreshHandler(refreshAll);
setUnauthorizedHandler(logout);
startAuth();
