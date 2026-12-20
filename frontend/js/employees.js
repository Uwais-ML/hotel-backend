import { $, actionButton, addOptionalNumber, cell, clearMessage, formValues, showMessage, store, submitChange, api } from "./core.js";
import { populateManagerSelect } from "./tasks.js";

export async function loadEmployees() {
  const container = $("employees-list");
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
    table.innerHTML = "<thead><tr><th>ID</th><th>Name</th><th>Email</th><th>Role</th><th>Salary</th><th>Branch</th><th>Manager</th><th>Actions</th></tr></thead>";
    const tbody = document.createElement("tbody");
    for (const emp of data) {
      const tr = document.createElement("tr");
      tr.append(cell(emp.id), cell(emp.name), cell(emp.email), cell(emp.role), cell(emp.salary), cell(emp.branch_id), cell(emp.manager_id));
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

$("employee-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const payload = formValues(e.target);
  addOptionalNumber(payload, "branch_id");
  addOptionalNumber(payload, "salary");
  if (payload.manager_id === "") delete payload.manager_id;
  if (payload.reason === "") delete payload.reason;
  await submitChange("POST", "/employees", payload, e.target);
});

async function editEmployee(emp) {
  const name = window.prompt("New name (leave empty to keep):", "");
  if (name === null) return;
  const role = window.prompt("New role (leave empty to keep):", "");
  if (role === null) return;
  const salary = window.prompt("New salary (leave empty to keep):", "");
  if (salary === null) return;
  const password = window.prompt("New password (leave empty to keep):", "");
  if (password === null) return;
  const reason = window.prompt("Reason:");
  if (reason === null) return;

  const payload = { reason };
  if (name.trim()) payload.name = name.trim();
  if (role.trim()) payload.role = role.trim();
  if (salary.trim()) payload.salary = Number(salary);
  if (password.trim()) payload.password = password.trim();
  await submitChange("PATCH", "/employees/" + emp.id, payload, null);
}

async function deleteEmployee(emp) {
  const reason = window.prompt("Reason to delete employee " + emp.id + ":");
  if (reason === null) return;
  if (!window.confirm("Delete employee " + emp.id + " (" + emp.name + ")?")) return;
  const query = "?reason=" + encodeURIComponent(reason.trim());
  await submitChange("DELETE", "/employees/" + emp.id + query, undefined, null);
}
