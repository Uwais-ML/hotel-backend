// App start: grouped sidebar, mobile bottom nav (<=4 + More), hash router, and refresh.

import {
  $,
  canManage,
  clearApiCache,
  clearMessage,
  el,
  hasAnyPermission,
  isCeo,
  prefetchGet,
  setRefreshHandler,
  setUnauthorizedHandler,
  showMessage,
  store,
} from "./core.js";
import { logout, startAuth } from "./auth.js";
import { hydrateIcons, icon } from "./icons.js";
import { closeDrawer, initTheme, openDrawer, toggleTheme } from "./ui.js";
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
import { loadBilling } from "./billing.js";
import { loadWhatsApp } from "./whatsapp.js";
import { loadAiAssistant, toggleCrmAgent } from "./ai.js";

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
  billing: "Billing & GST",
  whatsapp: "WhatsApp CRM",
  ai: "CRM Agent",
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
  billing: () => loadBilling(),
  whatsapp: () => loadWhatsApp(),
  ai: () => loadAiAssistant(),
};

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
  billing: ["GET /billing/invoices", "GET /payment-links"],
  whatsapp: ["GET /whatsapp/messages", "GET /whatsapp/templates"],
  ai: ["POST /ai/chat"],
};

const BOTTOM_NAV_ORDER = [
  { page: "dashboard", label: "Home", iconName: "dashboard" },
  { page: "rooms", label: "Rooms", iconName: "bed" },
  { page: "stays", label: "Stays", iconName: "key" },
  { page: "new-booking", label: "Book", iconName: "plus" },
  { page: "bookings", label: "Bookings", iconName: "calendar" },
  { page: "tasks", label: "Tasks", iconName: "task" },
  { page: "tickets", label: "Tickets", iconName: "ticket" },
  { page: "branches", label: "Branches", iconName: "branch" },
  { page: "resources", label: "Stock", iconName: "box" },
  { page: "customers", label: "Guests", iconName: "users" },
  { page: "billing", label: "Billing", iconName: "ticket" },
  { page: "whatsapp", label: "WhatsApp", iconName: "bell" },
  { page: "ai", label: "AI", iconName: "dashboard" },
  { page: "employees", label: "Team", iconName: "badge" },
];

export function canSeePage(name) {
  if (isCeo()) return true;
  const needed = PAGE_PERMISSIONS[name];
  if (!needed) return true;
  return hasAnyPermission(...needed);
}

function parseHash() {
  if (!location.hash && new URLSearchParams(location.search).get("code")) {
    return { name: "whatsapp", id: undefined };
  }
  const raw = (location.hash || "#/dashboard").replace(/^#\/?/, "");
  const [name, id] = raw.split("/");
  return { name: name || "dashboard", id };
}

function renderMobileBottomNav(activePage) {
  const nav = $("mobile-bottom-nav");
  if (!nav) return;
  nav.innerHTML = "";

  const permitted = BOTTOM_NAV_ORDER.filter((item) => canSeePage(item.page));
  const primary = permitted.slice(0, 4);
  for (const item of primary) {
    const a = el("a", "bnav-item" + (activePage === item.page ? " active" : ""));
    a.href = "#/" + item.page;
    a.dataset.page = item.page;
    a.append(icon(item.iconName), el("span", "", item.label));
    nav.append(a);
  }

  const moreBtn = el("button", "bnav-item");
  moreBtn.type = "button";
  moreBtn.setAttribute("aria-label", "More navigation");
  moreBtn.append(icon("more"), el("span", "", "More"));
  moreBtn.addEventListener("click", () => {
    const body = el("div", "more-nav-list");
    for (const item of permitted) {
      const a = el("a", "more-nav-link" + (activePage === item.page ? " active" : ""));
      a.href = "#/" + item.page;
      a.append(icon(item.iconName), el("span", "", PAGE_TITLES[item.page] || item.label));
      a.addEventListener("click", closeDrawer);
      body.append(a);
    }
    const notif = el("a", "more-nav-link" + (activePage === "notifications" ? " active" : ""));
    notif.href = "#/notifications";
    notif.append(icon("bell"), el("span", "", "Notifications"));
    notif.addEventListener("click", closeDrawer);
    body.append(notif);

    const themeBtn = el("button", "more-nav-link");
    themeBtn.type = "button";
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    themeBtn.append(icon(isDark ? "sun" : "moon"), el("span", "", isDark ? "Light theme" : "Dark theme"));
    themeBtn.addEventListener("click", () => {
      toggleTheme();
      closeDrawer();
    });
    body.append(themeBtn);

    const outBtn = el("button", "more-nav-link danger");
    outBtn.type = "button";
    outBtn.append(icon("logout"), el("span", "", "Log out"));
    outBtn.addEventListener("click", () => {
      closeDrawer();
      logout();
    });
    body.append(outBtn);
    openDrawer({ title: "Menu", bodyNode: body });
  });
  nav.append(moreBtn);
}

function applyRoleVisibility() {
  document.querySelectorAll("#main-nav a[data-page]").forEach((link) => {
    link.classList.toggle("hidden", !canSeePage(link.dataset.page));
  });
  // Hide empty nav group headings when a restricted employee cannot see any item in a group.
  document.querySelectorAll("#main-nav .nav-group").forEach((group) => {
    const visibleLinks = group.querySelectorAll("a[data-page]:not(.hidden)");
    group.classList.toggle("hidden", visibleLinks.length === 0);
  });
  document.querySelectorAll("[data-ceo]").forEach((node) => {
    node.classList.toggle("hidden", !isCeo());
  });
  const fab = $("crm-agent-fab");
  if (fab) fab.classList.toggle("hidden", !canSeePage("ai"));
  const active = parseHash().name;
  renderMobileBottomNav(active === "room" ? "rooms" : active);
}

function syncHeaderBell() {
  const navUnread = $("nav-unread");
  const headerBadge = $("header-bell-badge");
  if (!navUnread || !headerBadge) return;
  const copy = () => {
    headerBadge.textContent = navUnread.textContent;
    headerBadge.classList.toggle("hidden", navUnread.classList.contains("hidden") || !navUnread.textContent.trim());
  };
  copy();
  const observer = new MutationObserver(copy);
  observer.observe(navUnread, { childList: true, characterData: true, attributes: true, subtree: true });
}

let navSeq = 0;

function queueRoute() {
  return showCurrentPage().catch(() => {});
}

async function showCurrentPage() {
  if (!store.user) return;
  const seq = ++navSeq;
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
  // Switch visible view and active nav immediately so page transitions feel instant.
  document.querySelectorAll(".page").forEach((page) => {
    page.classList.toggle("hidden", page.id !== "page-" + name);
  });
  const navPage = name === "room" ? "rooms" : name;
  document.querySelectorAll("#main-nav a").forEach((link) => {
    link.classList.toggle("active", link.dataset.page === navPage);
  });
  renderMobileBottomNav(navPage);
  $("page-title").textContent = PAGE_TITLES[name] || "Hotel CRM";
  try {
    await PAGE_LOADERS[name](id);
  } catch (err) {
    if (seq === navSeq) showMessage(err.message, "error");
  }
}

let prefetchTimer = null;

function scheduleBackgroundPrefetch() {
  if (prefetchTimer) clearTimeout(prefetchTimer);
  const run = () => {
    if (!store.user) return;
    const targets = [
      ["rooms", "/rooms"],
      ["stays", "/stays"],
      ["bookings", "/bookings"],
      ["tasks", "/tasks"],
      ["tickets", "/tickets"],
      ["customers", "/customers"],
      ["resources", "/resources"],
      ["billing", "/billing/invoices"],
      ["whatsapp", "/whatsapp/messages"],
    ];
    for (const [page, endpoint] of targets) {
      if (canSeePage(page)) prefetchGet(endpoint);
    }
  };
  if (typeof window.requestIdleCallback === "function") {
    window.requestIdleCallback(run, { timeout: 1200 });
  } else {
    prefetchTimer = setTimeout(run, 250);
  }
}

async function refreshAll() {
  if (!store.user) return;
  applyRoleVisibility();
  const tasks = [];
  if (hasAnyPermission("GET /branches")) {
    tasks.push(loadBranches());
  } else {
    store.branches = [];
  }
  if (canManage()) {
    tasks.push(loadEmployees());
  } else {
    store.employeesCache = [];
  }
  tasks.push(loadNotifications());
  tasks.push(queueRoute());
  await Promise.allSettled(tasks);
  scheduleBackgroundPrefetch();
}

document.addEventListener("click", (event) => {
  const link = event.target.closest && event.target.closest('a[data-page="ai"], a[href="#/ai"]');
  if (link) {
    event.preventDefault();
    clearMessage();
    closeDrawer();
    toggleCrmAgent();
    return;
  }
  const navLink = event.target.closest && event.target.closest("#main-nav a");
  if (navLink) clearMessage();
});

window.addEventListener("hashchange", () => {
  clearMessage();
  queueRoute();
});

const refreshBtn = $("refresh-btn");
if (refreshBtn) {
  refreshBtn.addEventListener("click", () => {
    clearMessage();
    clearApiCache();
    refreshAll();
  });
}

initTheme();
hydrateIcons();
syncHeaderBell();
setRefreshHandler(refreshAll);
setUnauthorizedHandler(logout);
startAuth();
