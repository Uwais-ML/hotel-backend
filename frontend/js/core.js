// Shared helpers: session, API calls, messages and small DOM utilities.

const TOKEN_KEY = "hotel_token";
const USER_KEY = "hotel_user";

export const store = {
  user: null,
  employeesCache: [],
  branches: [],
  layout: null,
};

export const $ = (id) => document.getElementById(id);

let messageTimer = null;

export function showMessage(text, kind = "info") {
  const box = $("message");
  if (!box) return;
  box.textContent = text;
  box.className = kind;
  box.classList.remove("hidden");
  box.setAttribute("role", "status");
  if (messageTimer) clearTimeout(messageTimer);
  // Errors stay a little longer so the user can read them.
  messageTimer = setTimeout(() => {
    box.classList.add("hidden");
  }, kind === "error" ? 8000 : 4500);
}

export function clearMessage() {
  if (messageTimer) clearTimeout(messageTimer);
  $("message").classList.add("hidden");
}

export function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}

export function saveUser(info) {
  store.user = info;
  localStorage.setItem(USER_KEY, JSON.stringify(info));
}

export function saveSession(data) {
  localStorage.setItem(TOKEN_KEY, data.access_token);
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
}

export function clearSession() {
  clearApiCache();
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
  store.user = null;
  store.employeesCache = [];
  store.branches = [];
  store.layout = null;
}

let onUnauthorized = () => {};
export function setUnauthorizedHandler(handler) {
  onUnauthorized = handler;
}

let refreshHandler = async () => {};
export function setRefreshHandler(handler) {
  refreshHandler = handler;
}
export async function refreshApp() {
  await refreshHandler();
}

function errorFromResponse(res, data, token) {
  let detail = (data && data.detail) || res.statusText;
  if (Array.isArray(detail)) {
    detail = detail.map((e) => e.msg || JSON.stringify(e)).join("; ");
  }
  // Log out only if the failed request used the session that is still active.
  if (res.status === 401 && token && getToken() === token) onUnauthorized();
  return new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
}

const GET_CACHE_TTL_MS = 15000;
const getCache = new Map();
const inFlightGets = new Map();

export function clearApiCache() {
  getCache.clear();
  inFlightGets.clear();
}

export function prefetchGet(path) {
  const token = getToken();
  if (!token) return;
  const key = token + ":" + path;
  const cached = getCache.get(key);
  if (cached && Date.now() - cached.at < GET_CACHE_TTL_MS) return;
  if (inFlightGets.has(key)) return;
  api("GET", path).catch(() => {});
}

let pendingSubmit = null;

if (typeof document !== "undefined") {
  document.addEventListener(
    "submit",
    (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement)) return;
      if (form.dataset.submitting === "1") {
        event.preventDefault();
        event.stopImmediatePropagation();
        return;
      }
      const btn =
        event.submitter ||
        form.querySelector('button[type="submit"], button:not([type])');
      pendingSubmit = { form, btn, claimed: false };
      queueMicrotask(() => {
        if (pendingSubmit && !pendingSubmit.claimed) pendingSubmit = null;
      });
    },
    true
  );
}

export async function api(method, path, body) {
  const upperMethod = String(method || "GET").toUpperCase();
  const token = getToken();

  if (upperMethod === "GET" && body === undefined) {
    const key = (token || "") + ":" + path;
    const cached = getCache.get(key);
    if (cached && Date.now() - cached.at < GET_CACHE_TTL_MS) {
      return { status: cached.status, data: cached.data };
    }
    const pending = inFlightGets.get(key);
    if (pending) return pending;

    const reqPromise = (async () => {
      const headers = {};
      if (token) headers["Authorization"] = "Bearer " + token;
      const res = await fetch(path, { method: "GET", headers });
      let data = null;
      const text = await res.text();
      if (text) {
        try { data = JSON.parse(text); } catch { data = text; }
      }
      if (!res.ok) throw errorFromResponse(res, data, token);
      getCache.set(key, { status: res.status, data, at: Date.now() });
      return { status: res.status, data };
    })().finally(() => {
      inFlightGets.delete(key);
    });
    inFlightGets.set(key, reqPromise);
    return reqPromise;
  }

  let submitCtx = null;
  if (upperMethod !== "GET" && pendingSubmit) {
    submitCtx = pendingSubmit;
    submitCtx.claimed = true;
    pendingSubmit = null;
    submitCtx.form.dataset.submitting = "1";
    if (submitCtx.btn) {
      submitCtx.btn.disabled = true;
      submitCtx.btn.setAttribute("aria-busy", "true");
    }
  }
  try {
    const headers = {};
    if (token) headers["Authorization"] = "Bearer " + token;
    if (body !== undefined) headers["Content-Type"] = "application/json";

    const res = await fetch(path, {
      method: upperMethod,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    let data = null;
    const text = await res.text();
    if (text) {
      try { data = JSON.parse(text); } catch { data = text; }
    }
    if (!res.ok) throw errorFromResponse(res, data, token);
    clearApiCache();
    return { status: res.status, data };
  } finally {
    if (submitCtx) {
      delete submitCtx.form.dataset.submitting;
      if (submitCtx.btn) {
        submitCtx.btn.disabled = false;
        submitCtx.btn.removeAttribute("aria-busy");
      }
    }
  }
}

export async function uploadFile(path, file) {
  const form = new FormData();
  form.append("file", file);
  const headers = {};
  const token = getToken();
  if (token) headers["Authorization"] = "Bearer " + token;
  const res = await fetch(path, { method: "POST", headers, body: form });
  let data = null;
  const text = await res.text();
  if (text) {
    try { data = JSON.parse(text); } catch { data = text; }
  }
  if (!res.ok) throw errorFromResponse(res, data, token);
  return data;
}

export function formValues(form) {
  const out = {};
  for (const [key, value] of new FormData(form).entries()) {
    out[key] = typeof value === "string" ? value.trim() : value;
  }
  return out;
}

export function addOptionalNumber(payload, key) {
  if (payload[key] === "" || payload[key] === undefined) {
    delete payload[key];
  } else {
    payload[key] = Number(payload[key]);
  }
}

export function dropEmpty(payload) {
  for (const key of Object.keys(payload)) {
    if (payload[key] === "") delete payload[key];
  }
  return payload;
}

export function cell(text) {
  const td = document.createElement("td");
  td.textContent = text == null ? "-" : String(text);
  return td;
}

export function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function actionButton(label, className, onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.textContent = label;
  if (className) btn.className = className;
  btn.addEventListener("click", onClick);
  return btn;
}

export function isCeo() {
  return Boolean(store.user && store.user.user_type === "ceo");
}

function endpointPattern(template) {
  const parts = template.split(/\{[^/}]+\}/);
  const source = parts
    .map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))
    .join("[^/]+");
  return new RegExp("^" + source + "$");
}

// Access is only the endpoint list the CEO ticked. The role name gives nothing.
export function hasPermission(method, path) {
  if (isCeo()) return true;
  const perms = (store.user && store.user.permissions) || [];
  return perms.some((entry) => {
    if (entry === "*") return true;
    const [entryMethod, ...rest] = String(entry).split(" ");
    if (entryMethod !== method) return false;
    const template = rest.join(" ");
    return template === path || endpointPattern(template).test(path);
  });
}

export function hasAnyPermission(...entries) {
  if (isCeo()) return true;
  return entries.some((entry) => {
    const [method, ...rest] = entry.split(" ");
    return hasPermission(method, rest.join(" "));
  });
}

export function canManage() {
  return (
    isCeo() ||
    hasAnyPermission(
      "GET /employees",
      "POST /employees",
      "GET /employees/{employee_id}",
      "PATCH /employees/{employee_id}",
      "DELETE /employees/{employee_id}"
    )
  );
}

// Send a change. A non-CEO must give a reason, because the API raises a ticket.
export async function applyChange(method, path, payload) {
  let body = payload === undefined ? undefined : { ...payload };
  let url = path;
  if (!isCeo() && method !== "GET") {
    const reason = window.prompt("Reason for this change (a CEO must approve it):", "");
    if (reason === null) return { cancelled: true };
    if (!reason.trim()) {
      showMessage("A reason is required to raise a ticket.", "error");
      return { cancelled: true };
    }
    // Always use the query so it works for every endpoint model.
    url += (url.includes("?") ? "&" : "?") + "reason=" + encodeURIComponent(reason.trim());
  }
  clearMessage();
  const result = await api(method, url, body);
  if (result.status === 202) {
    showMessage(
      "Ticket #" + result.data.id + " raised (" + result.data.action +
        "). A CEO must accept it before the change is applied.",
      "info"
    );
  }
  return result;
}

function dateOnly(date) {
  return (
    date.getFullYear() +
    "-" +
    String(date.getMonth() + 1).padStart(2, "0") +
    "-" +
    String(date.getDate()).padStart(2, "0")
  );
}

export function todayString(offsetDays = 0) {
  return dateOnly(new Date(Date.now() + offsetDays * 24 * 60 * 60 * 1000));
}

export async function submitChange(method, path, payload, form) {
  try {
    clearMessage();
    const { status, data } = await api(method, path, payload);
    if (form) form.reset();
    if (status === 202) {
      showMessage(
        "Ticket #" + data.id + " raised (" + data.action + ", status " + data.status + "). A CEO must accept it before the change is applied.",
        "info"
      );
    } else {
      showMessage("Saved.", "ok");
    }
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
}

export const STAY_STATUS_LABELS = {
  upcoming: "Upcoming",
  check_in_pending: "Check-in pending",
  checked_in: "Checked in",
  check_out_pending: "Check-out pending",
  checked_out: "Checked out",
  booked: "Booked",
  in_progress: "In progress",
  completed: "Completed",
};

export function statusLabel(status) {
  return STAY_STATUS_LABELS[status] || status;
}

export function statusBadge(status) {
  const badge = document.createElement("span");
  badge.className = "badge status-" + status;
  badge.textContent = statusLabel(status);
  return badge;
}

export function formatWhen(value) {
  if (!value) return "-";
  const iso = /[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : value + "Z";
  const d = new Date(iso);
  return isNaN(d.getTime()) ? String(value) : d.toLocaleString();
}
