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

export function renderAuth() {
  const loggedIn = Boolean(store.user && getToken());
  $("login-view").classList.toggle("hidden", loggedIn);
  $("app-shell").classList.toggle("hidden", !loggedIn);
  if (loggedIn) {
    const user = store.user;
    const branch = user.branch_id != null ? " · Branch " + user.branch_id : "";
    $("who").textContent = user.name + " (" + user.role + branch + ")";
    const bizEl = $("header-business-name");
    if (bizEl) {
      bizEl.textContent = user.business_name || "Hotel CRM";
    }
    defaultDates();
    if (!location.hash) location.hash = "#/dashboard";
    refreshApp();
  } else {
    document.querySelectorAll(".page").forEach((page) => page.classList.add("hidden"));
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
    $("toggle-register-btn").classList.remove("hidden");
    const div = document.querySelector(".login-divider");
    if (div) div.classList.remove("hidden");
    $("login-heading").textContent = "Sign in";
    $("login-subheading").textContent = "Choose CEO or Employee access to continue.";
    $("ceo-login-form").classList.toggle("hidden", target !== "ceo");
    $("employee-login-form").classList.toggle("hidden", target !== "employee");
  });
});

function setRegisterMode(open) {
  $("ceo-register-form").classList.toggle("hidden", !open);
  $("toggle-register-btn").classList.toggle("hidden", open);
  const div = document.querySelector(".login-divider");
  if (div) div.classList.toggle("hidden", open);
  const tabs = document.querySelector(".tabs");
  if (tabs) tabs.classList.toggle("hidden", open);
  if (open) {
    $("ceo-login-form").classList.add("hidden");
    $("employee-login-form").classList.add("hidden");
    $("login-heading").textContent = "Register your business";
    $("login-subheading").textContent = "Create your own private hotel workspace.";
  } else {
    $("login-heading").textContent = "Sign in";
    $("login-subheading").textContent = "Choose CEO or Employee access to continue.";
    const activeTab = document.querySelector("[data-login-tab].active");
    const target = activeTab ? activeTab.dataset.loginTab : "ceo";
    $("ceo-login-form").classList.toggle("hidden", target !== "ceo");
    $("employee-login-form").classList.toggle("hidden", target !== "employee");
  }
}

$("toggle-register-btn").addEventListener("click", () => setRegisterMode(true));
$("cancel-register-btn").addEventListener("click", () => setRegisterMode(false));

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
