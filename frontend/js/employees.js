import { $, actionButton, addOptionalNumber, cell, clearMessage, formValues, isCeo, showMessage, store, submitChange, api } from "./core.js";
import { populateManagerSelect } from "./tasks.js";
import { loadPermissionOptions, renderPermissionPicker } from "./permissions.js";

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
      const access = (emp.permissions || []).length
        ? (emp.permissions || []).join(", ")
        : "No access yet";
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

async function editEmployee(emp) {
  const name = window.prompt("New name (leave empty to keep):", "");
  if (name === null) return;
  const role = window.prompt("New role name, free text (leave empty to keep):", "");
  if (role === null) return;
  const salary = window.prompt("New salary (leave empty to keep):", "");
  if (salary === null) return;
  const password = window.prompt("New password (leave empty to keep):", "");
  if (password === null) return;
  const access = window.prompt(
    "New access: comma-separated endpoint labels (leave empty to keep).\n" +
      "Example: GET /branches, POST /employees",
    ""
  );
  if (access === null) return;
  let reason = "";
  if (!isCeo()) {
    reason = window.prompt("Reason:");
    if (reason === null) return;
    if (!reason.trim()) {
      showMessage("A reason is required to raise a ticket.", "error");
      return;
    }
  }

  const payload = {};
  if (reason.trim()) payload.reason = reason.trim();
  if (name.trim()) payload.name = name.trim();
  if (role.trim()) payload.role = role.trim();
  if (salary.trim()) payload.salary = Number(salary);
  if (password.trim()) payload.password = password.trim();
  if (access.trim()) {
    payload.permissions = access.split(",").map((item) => item.trim()).filter(Boolean);
  }
  if (!Object.keys(payload).length) return;
  await submitChange("PATCH", "/employees/" + emp.id, payload, null);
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
