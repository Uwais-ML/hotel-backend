// Endpoint permission picker: the CEO clicks which endpoints an employee can use.

import { api, el, isCeo, store } from "./core.js";

let optionsCache = null;
let cacheKey = null;

export async function loadPermissionOptions() {
  const key = (store.user ? store.user.user_type + ":" + store.user.id : "") + ":" +
    JSON.stringify(isCeo() ? "*" : store.user.permissions || []);
  if (optionsCache && cacheKey === key) return optionsCache;
  cacheKey = key;
  if (isCeo()) {
    try {
      const { data } = await api("GET", "/permission-options");
      optionsCache = data;
    } catch {
      optionsCache = [];
    }
  } else {
    // A non-CEO can only pass on endpoints that they already have.
    optionsCache = (store.user.permissions || []).map((entry) => {
      const [method, ...rest] = String(entry).split(" ");
      return { method, path: rest.join(" "), label: entry };
    });
  }
  return optionsCache;
}

export function renderPermissionPicker(container, selected = []) {
  container.innerHTML = "";
  const chosen = new Set(selected);
  const list = el("div", "permission-list");
  const boxes = [];
  for (const option of optionsCache || []) {
    const label = el("label", "check-line permission-item");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = option.label;
    input.checked = chosen.has(option.label);
    label.append(input, document.createTextNode(" " + option.label));
    list.append(label);
    boxes.push(input);
  }
  if (!boxes.length) {
    list.append(el("p", "hint", "No endpoint options available."));
  }
  const actions = el("div", "actions");
  const all = document.createElement("button");
  all.type = "button";
  all.textContent = "Select all";
  all.addEventListener("click", () => boxes.forEach((box) => (box.checked = true)));
  const none = document.createElement("button");
  none.type = "button";
  none.textContent = "Clear";
  none.addEventListener("click", () => boxes.forEach((box) => (box.checked = false)));
  actions.append(all, none);
  container.append(actions, list);
  return {
    getSelected: () => boxes.filter((box) => box.checked).map((box) => box.value),
    setSelected: (values) => {
      const wanted = new Set(values || []);
      boxes.forEach((box) => (box.checked = wanted.has(box.value)));
    },
  };
}
