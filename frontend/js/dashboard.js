// Dashboard: welcome hero, 5-step setup checklist, 4 primary stats (with occupancy ring),
// and a compact secondary row. Warning colours appear only when something needs attention.
// Never displays a permission error as zero. Never displays any token.

import { $, api, el, hasAnyPermission, isCeo, showMessage, store, todayString } from "./core.js";
import { icon } from "./icons.js";
import { animateNumber, skeletonCards } from "./ui.js";

function statCard(value, label, href, accentClass = "accent-neutral", suffix = "") {
  const card = el("a", "stat-card " + accentClass);
  card.href = href;
  const valEl = el("div", "stat-value", "0");
  card.append(valEl, el("div", "stat-label", label));
  animateNumber(valEl, value, suffix);
  return card;
}

function occupancyRingCard(pct, occupied, total, href) {
  const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
  const r = 25;
  const circumference = 2 * Math.PI * r;
  const targetOffset = circumference * (1 - clamped / 100);

  const card = el("a", "stat-card stat-card-ring accent-primary");
  card.href = href;
  card.setAttribute(
    "aria-label",
    "Occupancy today: " + clamped + "% (" + occupied + " of " + total + " rooms)"
  );

  const wrapper = el("div", "occ-ring-wrapper");
  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("class", "occ-ring");
  svg.setAttribute("viewBox", "0 0 64 64");
  svg.setAttribute("width", "56");
  svg.setAttribute("height", "56");
  svg.setAttribute("aria-hidden", "true");

  const track = document.createElementNS(svgNS, "circle");
  track.setAttribute("class", "occ-ring-track");
  track.setAttribute("cx", "32");
  track.setAttribute("cy", "32");
  track.setAttribute("r", String(r));
  track.setAttribute("fill", "none");
  track.setAttribute("stroke-width", "6");

  const fill = document.createElementNS(svgNS, "circle");
  fill.setAttribute("class", "occ-ring-fill");
  fill.setAttribute("cx", "32");
  fill.setAttribute("cy", "32");
  fill.setAttribute("r", String(r));
  fill.setAttribute("fill", "none");
  fill.setAttribute("stroke-width", "6");
  fill.setAttribute("stroke-linecap", clamped > 0 ? "round" : "butt");
  fill.setAttribute("stroke-dasharray", circumference.toFixed(2));
  fill.setAttribute("stroke-dashoffset", circumference.toFixed(2));

  if (clamped === 0) {
    fill.style.opacity = "0";
  }

  svg.append(track, fill);

  const center = el("div", "occ-ring-content", clamped + "%");
  center.setAttribute("aria-hidden", "true");
  wrapper.append(svg, center);

  const meta = el("div", "ring-meta");
  meta.append(
    el("div", "stat-label", "Occupancy today"),
    el("div", "ring-sub", occupied + " of " + total + " rooms")
  );
  card.append(wrapper, meta);

  if (clamped > 0) {
    requestAnimationFrame(() => {
      fill.setAttribute("stroke-dashoffset", targetOffset.toFixed(2));
    });
  }
  return card;
}

function secondaryChip(value, label, href) {
  const chip = el("a", "secondary-stat");
  chip.href = href;
  const val = el("strong", "", String(value));
  const lbl = el("span", "", label);
  chip.append(val, lbl);
  return chip;
}

async function tryGet(path) {
  try {
    return (await api("GET", path)).data;
  } catch {
    return null;
  }
}

function renderHero() {
  const eyebrow = $("welcome-eyebrow");
  const heading = $("welcome-heading");
  const sub = $("welcome-subtitle");
  if (!heading || !sub) return;
  const user = store.user;
  if (!user) return;
  if (eyebrow) {
    eyebrow.textContent = user.business_name || "Workspace";
  }
  heading.textContent = "Welcome back, " + user.name;
  sub.textContent = isCeo()
    ? "Today's operations and pending approvals."
    : user.role + (user.branch_id != null ? " · Branch " + user.branch_id : "");
}

function renderQuickActions() {
  const section = $("dashboard-quick-card");
  if (!section) return;
  let visible = 0;
  section.querySelectorAll(".quick-link[data-requires]").forEach((node) => {
    const req = node.dataset.requires.split(",").map((s) => s.trim()).filter(Boolean);
    const allowed = isCeo() || hasAnyPermission(...req);
    node.classList.toggle("hidden", !allowed);
    if (allowed) visible += 1;
  });
  section.classList.toggle("hidden", visible === 0);
}

function renderSetupChecklist({ branches, categories, floors, rooms, employees }) {
  const box = $("onboarding-card");
  if (!box) return;
  if (!isCeo()) {
    box.classList.add("hidden");
    return;
  }
  const steps = [
    {
      done: Boolean(branches && branches.length > 0),
      title: "Branch",
      desc: "Create your first location.",
      href: "#/branches",
    },
    {
      done: Boolean(categories && categories.length > 0),
      title: "Categories",
      desc: "Add room types.",
      href: "#/rooms",
    },
    {
      done: Boolean(floors && floors.length > 0),
      title: "Floors",
      desc: "Add floors to your branch.",
      href: "#/rooms",
    },
    {
      done: Boolean(rooms && rooms.length > 0),
      title: "Rooms",
      desc: "Build your room board.",
      href: "#/rooms",
    },
    {
      done: Boolean(employees && employees.length > 0),
      title: "Staff",
      desc: "Invite staff and set access.",
      href: "#/employees",
    },
  ];
  const completed = steps.filter((s) => s.done).length;
  if (completed === steps.length) {
    box.classList.add("hidden");
    return;
  }

  box.innerHTML = "";
  const head = el("div", "onboarding-head");
  head.append(
    el("h2", "", "Finish setting up your hotel"),
    el("span", "onboarding-count", completed + " / " + steps.length + " done")
  );
  const progress = el("progress", "setup-progress");
  progress.max = steps.length;
  progress.value = completed;
  progress.setAttribute("aria-label", "Setup progress");

  const grid = el("div", "setup-steps");
  for (const step of steps) {
    const link = el("a", "setup-step" + (step.done ? " done" : ""));
    link.href = step.href;
    const check = el("span", "setup-check");
    check.append(icon(step.done ? "check" : "arrowRight"));
    const copy = el("div");
    copy.append(el("strong", "", step.title), el("span", "", step.desc));
    link.append(check, copy);
    grid.append(link);
  }
  box.append(head, progress, grid);
  box.classList.remove("hidden");
}

export async function loadDashboard() {
  renderHero();
  renderQuickActions();
  const primary = $("dashboard-stats");
  const secondary = $("dashboard-secondary-stats");
  primary.innerHTML = "";
  primary.append(skeletonCards(4));
  if (secondary) {
    secondary.innerHTML = "";
    secondary.classList.add("hidden");
  }

  try {
    const canBranches = hasAnyPermission("GET /branches");
    const canRooms = hasAnyPermission("GET /rooms");
    const canStays = hasAnyPermission("GET /stays");
    const canTasks = hasAnyPermission("GET /tasks");
    const canEmployees = hasAnyPermission("GET /employees");
    const canFloors = hasAnyPermission("GET /floors");
    const canAvailability = hasAnyPermission("GET /availability");

    const [branches, rooms, stays, tasks, employees, floors, tickets] = await Promise.all([
      canBranches ? tryGet("/branches") : Promise.resolve(null),
      canRooms ? tryGet("/rooms") : Promise.resolve(null),
      canStays ? tryGet("/stays") : Promise.resolve(null),
      canTasks ? tryGet("/tasks") : Promise.resolve(null),
      canEmployees ? tryGet("/employees") : Promise.resolve(null),
      canFloors ? tryGet("/floors") : Promise.resolve(null),
      tryGet("/tickets"),
    ]);

    let categories = null;
    if (isCeo() && branches && branches.length > 0) {
      categories = await tryGet("/branches/" + branches[0].id + "/room-categories");
    }

    renderSetupChecklist({ branches, categories, floors, rooms, employees });

    primary.innerHTML = "";

    // 1 & 2: Arrivals & Departures (warning colour ONLY when > 0)
    if (Array.isArray(stays)) {
      const arrivals = stays.filter((s) => s.can_check_in || s.status === "check_in_pending").length;
      const departures = stays.filter((s) => s.can_check_out || s.status === "check_out_pending").length;
      primary.append(
        statCard(arrivals, "Arrivals today", "#/stays", arrivals > 0 ? "accent-warning" : "accent-neutral"),
        statCard(departures, "Departures today", "#/stays", departures > 0 ? "accent-warning" : "accent-neutral")
      );
    }

    // 3: Occupancy ring using real availability data
    let freeRoomsCount = null;
    if (Array.isArray(rooms) && Array.isArray(branches) && branches.length > 0 && canAvailability) {
      const checkIn = todayString(0);
      const checkOut = todayString(1);
      let availableTotal = 0;
      let totalRoomsChecked = 0;
      let allOk = true;
      for (const branch of branches) {
        const data = await tryGet(
          "/availability?branch_id=" + branch.id +
            "&check_in_date=" + checkIn + "&check_out_date=" + checkOut
        );
        if (data && typeof data.available_count === "number" && typeof data.total_rooms === "number") {
          availableTotal += data.available_count;
          totalRoomsChecked += data.total_rooms;
        } else {
          allOk = false;
        }
      }
      if (allOk && totalRoomsChecked > 0) {
        const occupied = Math.max(0, totalRoomsChecked - availableTotal);
        const pct = Math.round((occupied / totalRoomsChecked) * 100);
        freeRoomsCount = availableTotal;
        primary.append(occupancyRingCard(pct, occupied, totalRoomsChecked, "#/rooms"));
      }
    }

    // 4: Pending approvals (warning/danger colour ONLY when > 0)
    if (Array.isArray(tickets)) {
      const pending = tickets.filter((t) => t.status === "pending" && !t.expired).length;
      primary.append(
        statCard(
          pending,
          isCeo() ? "Pending approvals" : "My pending tickets",
          "#/tickets",
          pending > 0 ? "accent-warning" : "accent-neutral"
        )
      );
    }

    // Compact secondary row
    if (secondary) {
      if (freeRoomsCount !== null) {
        secondary.append(secondaryChip(freeRoomsCount, "free rooms today", "#/rooms"));
      }
      if (Array.isArray(tasks)) {
        const waitingTasks = tasks.filter((t) => t.can_review || t.can_submit).length;
        secondary.append(secondaryChip(waitingTasks, "tasks needing action", "#/tasks"));
      }
      if (Array.isArray(branches)) {
        secondary.append(secondaryChip(branches.length, "branches", "#/branches"));
      }
      if (Array.isArray(rooms)) {
        secondary.append(secondaryChip(rooms.length, "total rooms", "#/rooms"));
      }
      secondary.classList.toggle("hidden", secondary.children.length === 0);
    }

    if (!primary.children.length && (!secondary || !secondary.children.length)) {
      primary.append(
        el("p", "empty", "No summary cards are available for your current access level.")
      );
    }
  } catch (err) {
    primary.innerHTML = "";
    showMessage(err.message, "error");
  }
}
