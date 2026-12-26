// Login, logout, business registration and session restore.

import {
  $,
  api,
  clearMessage,
  clearSession,
  getToken,
  refreshApp,
  saveSession,
  saveUser,
  showMessage,
  store,
} from "./core.js";
import { defaultDates } from "./availability.js";

export function logout() {
  clearSession();
  renderAuth();
}

const WELCOME_SEEN_KEY = "hotel_seen_welcome";

function observeWelcomeReveals() {
  const nodes = document.querySelectorAll("#welcome-view .reveal");
  if (!nodes.length) return;
  if (!("IntersectionObserver" in window)) {
    nodes.forEach((n) => n.classList.add("is-visible"));
    return;
  }
  const io = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          io.unobserve(entry.target);
        }
      }
    },
    { threshold: 0.12 }
  );
  nodes.forEach((n) => io.observe(n));
}

function showWelcome(open) {
  const welcome = $("welcome-view");
  const login = $("login-view");
  if (!welcome) return;
  welcome.classList.toggle("hidden", !open);
  login.classList.toggle("hidden", open);
  if (open) {
    window.scrollTo({ top: 0, behavior: "instant" });
    observeWelcomeReveals();
  }
}

export function renderAuth() {
  const loggedIn = Boolean(store.user && getToken());
  $("app-shell").classList.toggle("hidden", !loggedIn);
  if (loggedIn) {
    if ($("welcome-view")) $("welcome-view").classList.add("hidden");
    $("login-view").classList.add("hidden");
    const user = store.user;
    $("who").textContent = user.name + " · " + user.role;
    const bizEl = $("header-business-name");
    if (bizEl) {
      bizEl.textContent = user.business_name || "Hotel CRM";
    }
    defaultDates();
    if (!location.hash) location.hash = "#/dashboard";
    refreshApp();
  } else {
    document.querySelectorAll(".page").forEach((page) => page.classList.add("hidden"));
    const firstVisit = !localStorage.getItem(WELCOME_SEEN_KEY);
    showWelcome(firstVisit);
  }
}

$("logout-btn").addEventListener("click", logout);

document.querySelectorAll("[data-login-tab]").forEach((tab) => {
  tab.addEventListener("click", () => {
    const target = tab.dataset.loginTab;
    document.querySelectorAll("[data-login-tab]").forEach((t) => {
      const active = t === tab;
      t.classList.toggle("active", active);
      t.setAttribute("aria-selected", String(active));
    });
    $("ceo-register-form").classList.add("hidden");
    const footer = document.querySelector(".login-footer-action");
    if (footer) footer.classList.remove("hidden");
    $("login-heading").textContent = "Sign in";
    $("ceo-login-form").classList.toggle("hidden", target !== "ceo");
    $("employee-login-form").classList.toggle("hidden", target !== "employee");
  });
});

function setRegisterMode(open) {
  $("ceo-register-form").classList.toggle("hidden", !open);
  const footer = document.querySelector(".login-footer-action");
  if (footer) footer.classList.toggle("hidden", open);
  const tabs = document.querySelector(".tabs");
  if (tabs) tabs.classList.toggle("hidden", open);
  if (open) {
    $("ceo-login-form").classList.add("hidden");
    $("employee-login-form").classList.add("hidden");
    $("login-heading").textContent = "Register your business";
  } else {
    $("login-heading").textContent = "Sign in";
    const activeTab = document.querySelector("[data-login-tab].active");
    const target = activeTab ? activeTab.dataset.loginTab : "ceo";
    $("ceo-login-form").classList.toggle("hidden", target !== "ceo");
    $("employee-login-form").classList.toggle("hidden", target !== "employee");
  }
}

$("toggle-register-btn").addEventListener("click", () => setRegisterMode(true));
$("cancel-register-btn").addEventListener("click", () => setRegisterMode(false));

const showWelcomeBtn = $("show-welcome-btn");
if (showWelcomeBtn) {
  showWelcomeBtn.addEventListener("click", () => showWelcome(true));
}

document.querySelectorAll("[data-welcome-action]").forEach((btn) => {
  btn.addEventListener("click", () => {
    localStorage.setItem(WELCOME_SEEN_KEY, "1");
    showWelcome(false);
    setRegisterMode(btn.dataset.welcomeAction === "register");
  });
});

async function doLogin(path, payload) {
  try {
    clearMessage();
    const { data } = await api("POST", path, payload);
    saveSession(data);
    renderAuth();
    showMessage("Welcome back, " + data.name + ".", "ok");
  } catch (err) {
    showMessage(err.message, "error");
  }
}

function readForm(form) {
  const out = {};
  for (const [key, value] of new FormData(form).entries()) {
    out[key] = typeof value === "string" ? value.trim() : value;
  }
  return out;
}

$("ceo-login-form").addEventListener("submit", (e) => {
  e.preventDefault();
  doLogin("/auth/ceo/login", readForm(e.target));
});

$("employee-login-form").addEventListener("submit", (e) => {
  e.preventDefault();
  doLogin("/auth/employee/login", readForm(e.target));
});

$("ceo-register-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const payload = readForm(e.target);
    if (!payload.business_name) delete payload.business_name;
    const { data } = await api("POST", "/ceos/register", payload);
    e.target.reset();
    setRegisterMode(false);
    showMessage(
      "Business \"" + (data.business_name || data.name) + "\" registered. You can sign in now.",
      "ok"
    );
  } catch (err) {
    showMessage(err.message, "error");
  }
});

export function startAuth() {
  if (!getToken()) return renderAuth();
  api("GET", "/auth/me")
    .then(({ data }) => {
      saveUser({
        id: data.id,
        name: data.name,
        role: data.role,
        user_type: data.user_type,
        branch_id: data.branch_id,
        business_id: data.business_id,
        business_name: data.business_name,
        permissions: data.user_type === "ceo" ? ["*"] : data.permissions || [],
      });
      renderAuth();
    })
    .catch(() => logout());
}
