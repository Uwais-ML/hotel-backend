import { $, actionButton, cell, formValues, showMessage, store, submitChange, api } from "./core.js";
import { loadPermissionOptions, renderPermissionPicker } from "./permissions.js";

let managerPicker = null;

const BRANCH_SELECTS = ["layout-branch", "availability-branch", "employee-branch-select"];

export async function loadBranches() {
  const container = $("branches-list");
  try {
    const { data } = await api("GET", "/branches");
    store.branches = data;
    populateBranchSelects(data);
    container.innerHTML = "";
    if (!data.length) {
      container.innerHTML = '<p class="empty">No branches yet. Create one below.</p>';
      return;
    }
    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th>ID</th><th>Location</th><th>Manager</th><th>Actions</th></tr></thead>";
    const tbody = document.createElement("tbody");
    for (const b of data) {
      const tr = document.createElement("tr");
      const manager = managerName(b.manager_id);
      tr.append(cell(b.id), cell(b.location), cell(manager));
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

function managerName(managerId) {
  if (managerId == null) return "None (can be set later)";
  const emp = store.employeesCache.find((e) => e.id === managerId);
  return emp ? emp.name + " (#" + managerId + ")" : "#" + managerId;
}

$("branch-manager-toggle").addEventListener("change", async (e) => {
  $("branch-manager-fields").classList.toggle("hidden", !e.target.checked);
  if (e.target.checked && !managerPicker) {
    await loadPermissionOptions();
    managerPicker = renderPermissionPicker($("branch-manager-permission-list"), []);
  }
});

$("branch-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const values = formValues(e.target);
  const payload = { location: values.location };
  if (values.reason) payload.reason = values.reason;
  if ($("branch-manager-toggle").checked) {
    const fields = $("branch-manager-fields");
    const managerName = fields.querySelector('[name="manager_name"]').value.trim();
    const managerEmail = fields.querySelector('[name="manager_email"]').value.trim();
    const managerPassword = fields.querySelector('[name="manager_password"]').value;
    if (!managerName || !managerEmail || !managerPassword) {
      showMessage("Fill the manager name, email and password, or untick the manager box.", "error");
      return;
    }
    payload.manager = {
      name: managerName,
      email: managerEmail,
      password: managerPassword,
      permissions: managerPicker ? managerPicker.getSelected() : [],
    };
  }
  try {
    await submitChange("POST", "/branches", payload, e.target);
    if (e.target.reset) {
      $("branch-manager-toggle").checked = false;
      $("branch-manager-fields").classList.add("hidden");
      if (managerPicker) managerPicker.setSelected([]);
    }
  } catch (err) {
    showMessage(err.message, "error");
  }
});

async function editBranch(branch) {
  const location = window.prompt("New location (leave empty to keep):", "");
  if (location === null) return;
  const manager = window.prompt(
    "Manager employee ID (leave empty to keep, type 0 to remove the manager):",
    ""
  );
  if (manager === null) return;
  const reason = window.prompt("Reason:");
  if (reason === null) return;

  const payload = {};
  if (location.trim()) payload.location = location.trim();
  if (manager.trim()) payload.manager_id = manager.trim() === "0" ? null : Number(manager);
  if (reason.trim()) payload.reason = reason.trim();
  if (!Object.keys(payload).length) return;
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
  for (const id of BRANCH_SELECTS) {
    const select = $(id);
    if (!select) continue;
    const previous = select.value;
    select.innerHTML = "";
    if (!branchList.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "No branches yet";
      select.append(option);
      continue;
    }
    for (const b of branchList) {
      const option = document.createElement("option");
      option.value = String(b.id);
      option.textContent = b.id + " - " + b.location;
      select.append(option);
    }
    if (previous && branchList.some((b) => String(b.id) === previous)) {
      select.value = previous;
    } else if (id === "employee-branch-select" && store.user && store.user.branch_id != null) {
      select.value = String(store.user.branch_id);
    }
  }
}
