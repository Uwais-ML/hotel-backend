// Login, logout and the first screen shown after login.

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
    const branch = user.branch_id != null ? " (branch " + user.branch_id + ")" : "";
    $("who").textContent = user.name + " - " + user.role + branch;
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
    document.querySelectorAll("[data-login-tab]").forEach((t) =>
      t.classList.toggle("active", t === tab)
    );
    $("ceo-login-form").classList.toggle("hidden", target !== "ceo");
    $("employee-login-form").classList.toggle("hidden", target !== "employee");
  });
});

async function doLogin(path, payload) {
  try {
    clearMessage();
    const { data } = await api("POST", path, payload);
    saveSession(data);
    renderAuth();
    showMessage("Logged in as " + data.name + ".", "ok");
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
    const { data } = await api("POST", "/ceos/register", readForm(e.target));
    e.target.reset();
    showMessage("CEO " + data.name + " created. You can log in now.", "ok");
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
        permissions: data.user_type === "ceo" ? ["*"] : data.permissions || [],
      });
      renderAuth();
    })
    .catch(() => logout());
}
