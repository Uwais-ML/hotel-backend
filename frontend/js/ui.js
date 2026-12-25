// Shared UI primitives: theme switcher, skeletons, empty states, drawer, dialogs, Aadhaar mask.

import { el } from "./core.js";
import { icon } from "./icons.js";

const THEME_KEY = "hotel_theme";

export function getPreferredTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  if (saved === "light" || saved === "dark") return saved;
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
}

export function applyTheme(theme) {
  const next = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", next);
  localStorage.setItem(THEME_KEY, next);
  document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
    const isDark = next === "dark";
    btn.setAttribute("aria-label", isDark ? "Switch to light theme" : "Switch to dark theme");
    btn.title = isDark ? "Switch to light theme" : "Switch to dark theme";
    btn.innerHTML = "";
    btn.append(icon(isDark ? "sun" : "moon", "ico"));
  });
}

export function toggleTheme() {
  const current = document.documentElement.getAttribute("data-theme") || getPreferredTheme();
  applyTheme(current === "dark" ? "light" : "dark");
}

export function initTheme() {
  applyTheme(getPreferredTheme());
  document.addEventListener("click", (e) => {
    const btn = e.target.closest && e.target.closest("[data-theme-toggle]");
    if (btn) toggleTheme();
  });
}

/** Mask Aadhaar numbers everywhere in UI: shows only the last 4 digits. Never reveals full number. */
export function maskAadhaar(value) {
  if (value == null || value === "") return "-";
  const digits = String(value).replace(/\D/g, "");
  if (digits.length < 4) return "••••";
  return "•••• •••• " + digits.slice(-4);
}

export function skeletonCards(count = 4) {
  const frag = document.createDocumentFragment();
  for (let i = 0; i < count; i++) {
    const card = el("div", "stat-card skeleton-card");
    card.append(el("div", "skeleton skeleton-num"), el("div", "skeleton skeleton-line"));
    frag.append(card);
  }
  return frag;
}

export function emptyState({ iconName = "dashboard", title, description, ctaLabel, ctaHref }) {
  const box = el("div", "empty-state");
  box.append(icon(iconName, "empty-icon"), el("h3", "", title));
  if (description) box.append(el("p", "hint", description));
  if (ctaLabel && ctaHref) {
    const a = el("a", "btn-link primary", ctaLabel);
    a.href = ctaHref;
    box.append(a);
  }
  return box;
}

export function openDrawer({ title, bodyNode }) {
  let backdrop = document.getElementById("ui-drawer-backdrop");
  if (!backdrop) {
    backdrop = el("div", "drawer-backdrop hidden");
    backdrop.id = "ui-drawer-backdrop";
    const panel = el("div", "drawer-panel");
    panel.id = "ui-drawer-panel";
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-modal", "true");
    backdrop.append(panel);
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) closeDrawer();
    });
    document.body.append(backdrop);
  }
  const panel = document.getElementById("ui-drawer-panel");
  panel.innerHTML = "";
  const head = el("div", "drawer-head");
  head.append(el("h2", "", title));
  const closeBtn = el("button", "icon-btn");
  closeBtn.type = "button";
  closeBtn.setAttribute("aria-label", "Close");
  closeBtn.append(icon("x"));
  closeBtn.addEventListener("click", closeDrawer);
  head.append(closeBtn);
  const body = el("div", "drawer-body");
  if (bodyNode) body.append(bodyNode);
  panel.append(head, body);
  backdrop.classList.remove("hidden");
  document.addEventListener("keydown", onDrawerKey);
}

export function closeDrawer() {
  const backdrop = document.getElementById("ui-drawer-backdrop");
  if (backdrop) backdrop.classList.add("hidden");
  document.removeEventListener("keydown", onDrawerKey);
}

function onDrawerKey(e) {
  if (e.key === "Escape") closeDrawer();
}

export function prefersReducedMotion() {
  return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function animateNumber(node, target, suffix = "") {
  const numeric = Number(target);
  if (!Number.isFinite(numeric) || numeric <= 0 || prefersReducedMotion()) {
    node.textContent = String(target) + suffix;
    return;
  }
  const duration = 260;
  const start = performance.now();
  function frame(now) {
    const progress = Math.min((now - start) / duration, 1);
    const eased = 1 - Math.pow(1 - progress, 3);
    node.textContent = String(Math.round(numeric * eased)) + suffix;
    if (progress < 1) requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}
