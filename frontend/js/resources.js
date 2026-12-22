// Resources page: per-branch inventory and the CEO task to fill a resource up.

import {
  $,
  actionButton,
  api,
  applyChange,
  clearMessage,
  el,
  formValues,
  hasAnyPermission,
  isCeo,
  refreshApp,
  showMessage,
  store,
  formatWhen,
} from "./core.js";

function canEditResources() {
  return hasAnyPermission(
    "POST /resources",
    "PATCH /resources/{resource_id}",
    "DELETE /resources/{resource_id}"
  );
}

function fillBranchSelect() {
  const select = $("resource-branch");
  const previous = select.value;
  select.innerHTML = "";
  let branches = store.branches || [];
  if (!branches.length && !isCeo() && store.user && store.user.branch_id) {
    branches = [{ id: store.user.branch_id, location: "My branch (#" + store.user.branch_id + ")" }];
  }
  if (!branches.length) {
    const option = el("option", "", "Create a branch first");
    option.value = "";
    select.append(option);
    return;
  }
  for (const branch of branches) {
    const option = el("option", "", branch.location + " (#" + branch.id + ")");
    option.value = String(branch.id);
    select.append(option);
  }
  if (!isCeo() && store.user && store.user.branch_id) {
    select.value = String(store.user.branch_id);
    select.disabled = true;
  } else if (previous && branches.some((b) => String(b.id) === previous)) {
    select.value = previous;
  }
}

export async function loadResources() {
  fillBranchSelect();
  $("resource-admin").classList.toggle("hidden", !hasAnyPermission("POST /resources"));
  const container = $("resources-list");
  const branchId = $("resource-branch").value;
  if (!branchId && isCeo()) {
    container.innerHTML = '<p class="empty">Create a branch first on the Branches page.</p>';
    return;
  }
  try {
    const path = branchId ? "/resources?branch_id=" + branchId : "/resources";
    const { data } = await api("GET", path);
    renderResources(data || []);
  } catch (err) {
    container.innerHTML = "";
    showMessage(err.message, "error");
  }
}

function renderResources(rows) {
  const container = $("resources-list");
  container.innerHTML = "";
  if (!rows.length) {
    container.innerHTML =
      '<p class="empty">No resources in this branch yet. Add one below, or ask a CEO to add it.</p>';
    return;
  }
  const table = el("table");
  table.innerHTML =
    "<thead><tr><th>Resource</th><th>Quantity</th><th>Unit</th><th>Notes</th><th>Branch</th><th>Updated</th><th>Actions</th></tr></thead>";
  const tbody = el("tbody");
  const canEdit = hasAnyPermission("PATCH /resources/{resource_id}");
  const canDelete = hasAnyPermission("DELETE /resources/{resource_id}");
  for (const row of rows) {
    const tr = el("tr");
    tr.append(
      el("td", "", row.name + " (#" + row.id + ")"),
      el("td", "", String(row.quantity)),
      el("td", "", row.unit || "-"),
      el("td", "", row.notes || "-"),
      el("td", "", row.branch_location || "#" + row.branch_id),
      el("td", "", formatWhen(row.updated_at))
    );
    const actions = el("td", "actions");
    if (isCeo()) {
      actions.append(
        actionButton("Ask manager to fill up", "", () => requestFill(row))
      );
    }
    if (canEdit) actions.append(actionButton("Edit", "", () => editResource(row)));
    if (canDelete) actions.append(actionButton("Delete", "danger", () => deleteResource(row)));
    if (!actions.children.length) actions.textContent = "-";
    tr.append(actions);
    tbody.append(tr);
  }
  table.append(tbody);
  container.append(table);
}

$("resource-branch").addEventListener("change", () => {
  clearMessage();
  loadResources();
});

$("resource-refresh-btn").addEventListener("click", () => {
  clearMessage();
  loadResources();
});

$("resource-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const values = formValues(e.target);
  const branchId = Number($("resource-branch").value);
  if (!branchId) {
    showMessage("Select a branch first.", "error");
    return;
  }
  const quantity = Number(values.quantity);
  if (values.quantity === "" || !Number.isInteger(quantity) || quantity < 0) {
    showMessage("Quantity must be a whole number, 0 or more.", "error");
    return;
  }
  const payload = { branch_id: branchId, name: values.name, quantity };
  if (values.unit) payload.unit = values.unit;
  if (values.notes) payload.notes = values.notes;
  try {
    const res = await applyChange("POST", "/resources", payload);
    if (!res || res.cancelled) return;
    e.target.reset();
    if (res.status !== 202) showMessage("Resource added.", "ok");
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
});

async function editResource(resource) {
  const name = window.prompt("Resource name (leave empty to keep):", resource.name);
  if (name === null) return;
  const quantityText = window.prompt(
    "Quantity (leave empty to keep):",
    String(resource.quantity)
  );
  if (quantityText === null) return;
  const unit = window.prompt("Unit (leave empty to keep):", resource.unit || "");
  if (unit === null) return;
  const notes = window.prompt("Notes (leave empty to keep):", resource.notes || "");
  if (notes === null) return;
  const payload = {};
  if (name.trim()) payload.name = name.trim();
  if (quantityText.trim() !== "") {
    const quantity = Number(quantityText);
    if (!Number.isInteger(quantity) || quantity < 0) {
      showMessage("Quantity must be a whole number, 0 or more.", "error");
      return;
    }
    payload.quantity = quantity;
  }
  if (unit.trim()) payload.unit = unit.trim();
  if (notes.trim()) payload.notes = notes.trim();
  if (!Object.keys(payload).length) return;
  try {
    const res = await applyChange("PATCH", "/resources/" + resource.id, payload);
    if (!res || res.cancelled) return;
    if (res.status !== 202) showMessage("Resource saved.", "ok");
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
}

async function deleteResource(resource) {
  if (!window.confirm("Delete resource " + resource.name + "?")) return;
  try {
    const res = await applyChange("DELETE", "/resources/" + resource.id);
    if (!res || res.cancelled) return;
    if (res.status !== 202) showMessage("Resource deleted.", "ok");
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
}

async function requestFill(resource) {
  const quantityText = window.prompt(
    "Ask the branch manager to fill " + resource.name + " up to this quantity:",
    String(resource.quantity)
  );
  if (quantityText === null) return;
  const quantity = Number(quantityText);
  if (!Number.isInteger(quantity) || quantity < 0) {
    showMessage("Quantity must be a whole number, 0 or more.", "error");
    return;
  }
  const note = window.prompt("Note for the manager (optional):", "");
  if (note === null) return;
  const timerText = window.prompt("Timer in minutes (optional):", "");
  if (timerText === null) return;
  const payload = { quantity };
  if (note.trim()) payload.note = note.trim();
  if (timerText.trim() !== "") {
    const minutes = Number(timerText);
    if (!Number.isInteger(minutes) || minutes < 1) {
      showMessage("Timer must be a whole number of minutes, 1 or more.", "error");
      return;
    }
    payload.timer_minutes = minutes;
  }
  try {
    clearMessage();
    const { data } = await api("POST", "/resources/" + resource.id + "/request", payload);
    showMessage(
      "Task #" + data.task.id + " given to " + data.task.assignee_name +
        " to fill up " + resource.name + " to " + quantity + ".",
      "ok"
    );
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
}
