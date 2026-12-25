import { $, actionButton, addOptionalNumber, cell, clearMessage, formValues, isCeo, refreshApp, showMessage, store, submitChange, api, el } from "./core.js";
import { populateManagerSelect } from "./tasks.js";
import { loadPermissionOptions, renderPermissionPicker, summarizePermissions } from "./permissions.js";
import { closeDrawer, openDrawer } from "./ui.js";

let employeePicker = null;

async function ensureEmployeePicker() {
  if (employeePicker) return employeePicker;
  await loadPermissionOptions();
  employeePicker = renderPermissionPicker($("employee-permission-list"), []);
  return employeePicker;
}

export async function loadEmployees() {
  const container = $("employees-list");
  await ensureEmployeePicker();
  try {
    const { data } = await api("GET", "/employees");
    store.employeesCache = data;
    populateManagerSelect();
    container.innerHTML = "";
    if (!data.length) {
      container.innerHTML = '<p class="empty">No employees yet.</p>';
      return;
    }
    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th>ID</th><th>Name</th><th>Email</th><th>Role</th><th>Salary</th><th>Branch</th><th>Manager</th><th>Access</th><th>Actions</th></tr></thead>";
    const tbody = document.createElement("tbody");
    for (const emp of data) {
      const tr = document.createElement("tr");
      const access = summarizePermissions(emp.permissions);
      tr.append(
        cell(emp.id), cell(emp.name), cell(emp.email), cell(emp.role), cell(emp.salary),
        cell(emp.branch_id), cell(emp.manager_id == null ? "None" : emp.manager_id),
        cell(access)
      );
      const td = document.createElement("td");
      td.className = "actions";
      td.append(
        actionButton("Edit", "", () => editEmployee(emp)),
        actionButton("Delete", "danger", () => deleteEmployee(emp))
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

async function submitEmployeeForm(event) {
  event.preventDefault();
  const form = event.target;
  const picker = await ensureEmployeePicker();
  const payload = formValues(form);
  if (payload.branch_id === "" || payload.branch_id === undefined) {
    showMessage("Choose a branch first.", "error");
    return;
  }
  payload.branch_id = Number(payload.branch_id);
  payload.permissions = picker.getSelected();
  addOptionalNumber(payload, "salary");
  addOptionalNumber(payload, "manager_id");
  if (payload.reason === "") delete payload.reason;
  try {
    clearMessage();
    const { status, data } = await api("POST", "/employees", payload);
    form.reset();
    picker.setSelected([]);
    if (status === 202) {
      showMessage(
        "Ticket #" + data.id + " raised (" + data.action + "). A CEO must accept it before the employee is created.",
        "info"
      );
    } else {
      showMessage("Employee created.", "ok");
    }
    await loadEmployees();
  } catch (err) {
    showMessage(err.message, "error");
  }
}

$("employee-create-form").addEventListener("submit", submitEmployeeForm);

function drawerField(labelText, inputEl, spanFull = false) {
  const label = document.createElement("label");
  if (spanFull) label.className = "span-2";
  label.append(document.createTextNode(labelText + " "), inputEl);
  return label;
}

async function editEmployee(emp) {
  await loadPermissionOptions();
  const form = document.createElement("form");
  form.className = "drawer-form";

  const nameInput = document.createElement("input");
  nameInput.name = "name";
  nameInput.required = true;
  nameInput.value = emp.name || "";

  const roleInput = document.createElement("input");
  roleInput.name = "role";
  roleInput.required = true;
  roleInput.value = emp.role || "";

  const salaryInput = document.createElement("input");
  salaryInput.name = "salary";
  salaryInput.type = "number";
  salaryInput.min = "0";
  salaryInput.value = emp.salary == null ? "" : String(emp.salary);

  const passwordInput = document.createElement("input");
  passwordInput.name = "password";
  passwordInput.type = "password";
  passwordInput.minLength = 4;
  passwordInput.placeholder = "Leave blank to keep current";

  form.append(
    drawerField("Name", nameInput),
    drawerField("Role", roleInput),
    drawerField("Salary", salaryInput),
    drawerField("New password", passwordInput)
  );

  let reasonInput = null;
  if (!isCeo()) {
    reasonInput = document.createElement("input");
    reasonInput.name = "reason";
    reasonInput.required = true;
    reasonInput.placeholder = "Why is this change needed?";
    form.append(drawerField("Reason (required for ticket)", reasonInput, true));
  }

  const permWrap = el("div", "span-2");
  permWrap.append(el("p", "hint", "Features this staff member can access"));
  const permBox = el("div");
  const picker = renderPermissionPicker(permBox, emp.permissions || []);
  permWrap.append(permBox);
  form.append(permWrap);

  const actions = el("div", "actions span-2");
  const saveBtn = document.createElement("button");
  saveBtn.type = "submit";
  saveBtn.className = "primary";
  saveBtn.textContent = isCeo() ? "Save changes" : "Raise ticket";
  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "ghost";
  cancelBtn.textContent = "Cancel";
  cancelBtn.addEventListener("click", closeDrawer);
  actions.append(saveBtn, cancelBtn);
  form.append(actions);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const payload = {};
    const nextName = nameInput.value.trim();
    const nextRole = roleInput.value.trim();
    const nextSalary = salaryInput.value.trim();
    const nextPassword = passwordInput.value.trim();
    const nextPerms = picker.getSelected();

    if (reasonInput) {
      const reason = reasonInput.value.trim();
      if (!reason) {
        showMessage("A reason is required to raise a ticket.", "error");
        return;
      }
      payload.reason = reason;
    }
    if (nextName && nextName !== emp.name) payload.name = nextName;
    if (nextRole && nextRole !== emp.role) payload.role = nextRole;
    if (nextSalary !== "" && Number(nextSalary) !== emp.salary) {
      payload.salary = Number(nextSalary);
    }
    if (nextPassword) payload.password = nextPassword;
    const prevPerms = JSON.stringify([...(emp.permissions || [])].sort());
    const currPerms = JSON.stringify([...nextPerms].sort());
    if (currPerms !== prevPerms) payload.permissions = nextPerms;

    if (!Object.keys(payload).filter((k) => k !== "reason").length) {
      closeDrawer();
      return;
    }

    try {
      clearMessage();
      const { status, data } = await api("PATCH", "/employees/" + emp.id, payload);
      closeDrawer();
      if (status === 202) {
        showMessage(
          "Ticket #" + data.id + " raised (" + data.action + ", status " + data.status + "). A CEO must accept it before the change is applied.",
          "info"
        );
      } else {
        showMessage("Employee updated.", "ok");
      }
      await refreshApp();
    } catch (err) {
      showMessage(err.message, "error");
    }
  });

  openDrawer({ title: "Edit " + emp.name, bodyNode: form });
}

async function deleteEmployee(emp) {
  const reason = window.prompt("Reason to delete employee " + emp.id + ":");
  if (reason === null) return;
  if (!isCeo() && !reason.trim()) {
    showMessage("A reason is required to raise a ticket.", "error");
    return;
  }
  if (!window.confirm("Delete employee " + emp.id + " (" + emp.name + ")?")) return;
  const query = reason.trim() ? "?reason=" + encodeURIComponent(reason.trim()) : "";
  await submitChange("DELETE", "/employees/" + emp.id + query, undefined, null);
}
