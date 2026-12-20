import { $, actionButton, addOptionalNumber, cell, clearMessage, formValues, showMessage, submitChange, api } from "./core.js";

export async function loadBranches() {
  const container = $("branches-list");
  try {
    const { data } = await api("GET", "/branches");
    populateBranchSelects(data);
    container.innerHTML = "";
    if (!data.length) {
      container.innerHTML = '<p class="empty">No branches yet.</p>';
      return;
    }
    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th>ID</th><th>Location</th><th>Manager</th><th>Normal rooms</th><th>Deluxe rooms</th><th>Actions</th></tr></thead>";
    const tbody = document.createElement("tbody");
    for (const b of data) {
      const tr = document.createElement("tr");
      tr.append(cell(b.id), cell(b.location), cell(b.manager_id), cell(b.normal_rooms_available), cell(b.deluxe_rooms_available));
      const td = document.createElement("td");
      td.className = "actions";
      td.append(
        actionButton("Edit", "", () => editBranch(b)),
        actionButton("Delete", "danger", () => deleteBranch(b))
      );
      tr.append(td);
      tbody.append(tr);
    }
    table.append(tbody);
    container.append(table);
  } catch (err) {
    container.innerHTML = "";
    showMessage(err.message, "error");
  }
}

$("branch-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const payload = formValues(e.target);
  addOptionalNumber(payload, "manager_id");
  addOptionalNumber(payload, "normal_rooms_available");
  addOptionalNumber(payload, "deluxe_rooms_available");
  await submitChange("POST", "/branches", payload, e.target);
});

async function editBranch(branch) {
  const location = window.prompt("New location (leave empty to keep):", "");
  if (location === null) return;
  const normal = window.prompt("Normal rooms available:", String(branch.normal_rooms_available));
  if (normal === null) return;
  const deluxe = window.prompt("Deluxe rooms available:", String(branch.deluxe_rooms_available));
  if (deluxe === null) return;
  const manager = window.prompt("Manager ID (leave empty to keep):", "");
  if (manager === null) return;
  const reason = window.prompt("Reason:");
  if (reason === null) return;

  const payload = { reason };
  if (location.trim()) payload.location = location.trim();
  if (normal.trim()) payload.normal_rooms_available = Number(normal);
  if (deluxe.trim()) payload.deluxe_rooms_available = Number(deluxe);
  if (manager.trim()) payload.manager_id = Number(manager);
  await submitChange("PATCH", "/branches/" + branch.id, payload, null);
}

async function deleteBranch(branch) {
  const reason = window.prompt("Reason to delete branch " + branch.id + ":");
  if (reason === null) return;
  if (!window.confirm("Delete branch " + branch.id + " (" + branch.location + ")?")) return;
  const query = "?reason=" + encodeURIComponent(reason.trim());
  await submitChange("DELETE", "/branches/" + branch.id + query, undefined, null);
}


function populateBranchSelects(branchList) {
  for (const id of ["layout-branch", "availability-branch"]) {
    const select = $(id);
    const previous = select.value;
    select.innerHTML = "";
    for (const b of branchList) {
      const option = document.createElement("option");
      option.value = String(b.id);
      option.textContent = b.id + " - " + b.location;
      select.append(option);
    }
    if (previous && branchList.some((b) => String(b.id) === previous)) {
      select.value = previous;
    }
  }
}
