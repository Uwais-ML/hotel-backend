// Shared helpers: session, API calls, messages and small DOM utilities.

const TOKEN_KEY = "hotel_token";
const USER_KEY = "hotel_user";

export const store = {
  user: null,
  employeesCache: [],
};

export const $ = (id) => document.getElementById(id);

export function showMessage(text, kind = "info") {
  const box = $("message");
  box.textContent = text;
  box.className = kind;
  box.classList.remove("hidden");
}

export function clearMessage() {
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
  });
}

export function clearSession() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
  store.user = null;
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

export async function api(method, path, body) {
  const headers = {};
  const token = getToken();
  if (token) headers["Authorization"] = "Bearer " + token;
  if (body !== undefined) headers["Content-Type"] = "application/json";

  const res = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = null;
  const text = await res.text();
  if (text) {
    try { data = JSON.parse(text); } catch { data = text; }
  }
  if (!res.ok) throw errorFromResponse(res, data, token);
  return { status: res.status, data };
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
