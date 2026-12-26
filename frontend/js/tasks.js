import { $, actionButton, api, cell, clearMessage, formValues, isCeo, refreshApp, showMessage, store, formatWhen } from "./core.js";

const TASK_STATUS_LABELS = {
  assigned: "Assigned",
  in_progress: "In progress",
  submitted: "Waiting for approval",
  approved: "Approved",
  rejected: "Rejected",
};

function formatRemaining(seconds) {
  if (seconds == null) return "";
  const abs = Math.abs(seconds);
  const hours = Math.floor(abs / 3600);
  const minutes = Math.floor((abs % 3600) / 60);
  const text = hours ? hours + "h " + minutes + "m" : minutes + "m";
  return seconds >= 0 ? text + " left" : "overdue by " + text;
}

function historyText(history) {
  return (history || [])
    .map((h) => {
      if (h.action === "created" || h.action === "forwarded") {
        return h.by_name + " -> " + h.to_name + " (" + h.action + ")";
      }
      if (h.action === "timer") return h.by_name + " set timer " + h.timer_minutes + " min";
      return h.by_name + " " + h.action;
    })
    .join("; ");
}

export function populateManagerSelect() {
  const select = $("task-manager-select");
  if (!select) return;
  const previous = select.value;
  select.innerHTML = "";
  const workers = store.employeesCache;
  if (!workers.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "No employees yet. Add an employee first.";
    select.append(option);
    return;
  }
  for (const m of workers) {
    const option = document.createElement("option");
    option.value = String(m.id);
    option.textContent = m.name + " (#" + m.id + ", " + m.role + ") - branch " + m.branch_id;
    select.append(option);
  }
  if (previous && workers.some((m) => String(m.id) === previous)) select.value = previous;
}

function makeEmployeeField(task, labelText, excludeId) {
  const label = document.createElement("label");
  label.textContent = labelText + " ";
  const options = store.employeesCache.filter(
    (e) => e.branch_id === task.branch_id && e.id !== excludeId
  );
  let input;
  if (options.length) {
    input = document.createElement("select");
    input.required = true;
    for (const e of options) {
      const option = document.createElement("option");
      option.value = String(e.id);
      option.textContent =
        e.name + " (#" + e.id + ", " + e.role + ", salary " + (e.salary != null ? e.salary : 0) + ")";
      input.append(option);
    }
  } else {
    input = document.createElement("input");
    input.type = "number";
    input.min = "1";
    input.placeholder = "Employee ID";
    input.required = true;
  }
  label.append(input);
  return { label, input };
}

function closeTaskPanel() {
  const panel = $("task-action-panel");
  panel.classList.add("hidden");
  panel.innerHTML = "";
}

function taskStatusBadge(task) {
  const wrap = document.createElement("span");
  const badge = document.createElement("span");
  badge.className = "badge task-" + task.status;
  badge.textContent = TASK_STATUS_LABELS[task.status] || task.status;
  wrap.append(badge);
  if (task.overdue) {
    const overdue = document.createElement("span");
    overdue.className = "badge overdue";
    overdue.textContent = "Overdue";
    wrap.append(" ", overdue);
  }
  return wrap;
}

export async function loadTasks() {
  const container = $("tasks-list");
  $("task-create-box").classList.toggle("hidden", !isCeo());
  populateManagerSelect();
  try {
    const { data } = await api("GET", "/tasks");
    container.innerHTML = "";
    if (!data.length) {
      container.innerHTML = '<p class="empty">No tasks yet.</p>';
      return;
    }
    const table = document.createElement("table");
    table.innerHTML =
      "<thead><tr><th>ID</th><th>Task</th><th>From -> To</th><th>Timer</th><th>Status</th><th>Work / change</th><th>Actions</th></tr></thead>";
    const tbody = document.createElement("tbody");
    for (const t of data) {
      const tr = document.createElement("tr");
      const taskTd = document.createElement("td");
      const title = document.createElement("strong");
      title.textContent = t.title;
      taskTd.append(title);
      if (t.description) {
        const desc = document.createElement("div");
        desc.className = "hint";
        desc.textContent = t.description;
        taskTd.append(desc);
      }
      const history = historyText(t.history);
      if (history) {
        const hs = document.createElement("div");
        hs.className = "hint";
        hs.textContent = history;
        taskTd.append(hs);
      }

      const flowTd = cell((t.given_by_name || "-") + " -> " + (t.assignee_name || "-") + " (branch " + (t.branch_location || t.branch_id) + ")");

      let timerText = "-";
      if (t.timer_minutes) timerText = t.timer_minutes + " min";
      if (t.due_at) timerText += " | due " + formatWhen(t.due_at);
      if (t.remaining_seconds != null) timerText += " | " + formatRemaining(t.remaining_seconds);
      const timerTd = cell(timerText);

      const statusTd = document.createElement("td");
      statusTd.append(taskStatusBadge(t));

      const workTd = document.createElement("td");
      if (t.submission_summary) {
        const done = document.createElement("div");
        done.textContent = "Done: " + t.submission_summary;
        workTd.append(done);
      }
      if (t.change_summary) {
        const change = document.createElement("div");
        change.className = "hint";
        change.textContent =
          (t.status === "approved" ? "Applied change: " : "Proposed change (not applied yet): ") +
          t.change_summary;
        workTd.append(change);
      }
      if (t.review_note) {
        const note = document.createElement("div");
        note.className = "hint";
        note.textContent = "Note: " + t.review_note;
        workTd.append(note);
      }
      if (!workTd.children.length) workTd.textContent = "-";

      const actionsTd = document.createElement("td");
      actionsTd.className = "actions";
      if (t.can_forward) actionsTd.append(actionButton("Forward", "", () => openForwardPanel(t)));
      if (t.can_set_timer) actionsTd.append(actionButton("Set timer", "", () => setTaskTimer(t)));
      if (t.can_submit) {
        actionsTd.append(
          actionButton(t.status === "rejected" ? "Submit again" : "Complete work", "", () => openCompletePanel(t))
        );
      }
      if (t.can_review) {
        actionsTd.append(
          actionButton("Approve", "", () => reviewTask(t, true, statusTd, workTd, actionsTd)),
          actionButton("Reject", "danger", () => reviewTask(t, false, statusTd, workTd, actionsTd))
        );
      }
      if (!actionsTd.children.length) actionsTd.textContent = "-";

      tr.append(cell(t.id), taskTd, flowTd, timerTd, statusTd, workTd, actionsTd);
      tbody.append(tr);
    }
    table.append(tbody);
    container.append(table);
  } catch (err) {
    container.innerHTML = "";
    showMessage(err.message, "error");
  }
}

$("task-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const values = formValues(e.target);
  if (!values.assignee_id) {
    showMessage("Add an employee first, then give the task.", "error");
    return;
  }
  const payload = { title: values.title, assignee_id: Number(values.assignee_id) };
  if (values.description) payload.description = values.description;
  if (values.timer_minutes !== "") {
    const minutes = Number(values.timer_minutes);
    if (!Number.isInteger(minutes) || minutes < 1) {
      showMessage("Timer must be a whole number of minutes, 1 or more.", "error");
      return;
    }
    payload.timer_minutes = minutes;
  }
  try {
    clearMessage();
    const { data } = await api("POST", "/tasks", payload);
    showMessage("Task #" + data.id + " given to " + data.assignee_name + ".", "ok");
    e.target.reset();
    populateManagerSelect();
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
});

async function setTaskTimer(task) {
  const current = task.timer_minutes ? String(task.timer_minutes) : "";
  const minutes = window.prompt("Timer in minutes for task #" + task.id + ":", current);
  if (minutes === null) return;
  const value = Number(minutes);
  if (!Number.isInteger(value) || value < 1) {
    showMessage("Enter a whole number of minutes (1 or more).", "error");
    return;
  }
  try {
    clearMessage();
    await api("POST", "/tasks/" + task.id + "/timer", { minutes: value });
    showMessage("Timer set for " + value + " minutes.", "ok");
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
}

async function reviewTask(task, approve, statusTd, workTd, actionsTd) {
  const label = approve ? "Approve" : "Reject";
  const note = window.prompt(label + " task #" + task.id + " (optional note):", "");
  if (note === null) return;
  const cleanNote = note.trim();
  const nextStatus = approve ? "approved" : "rejected";
  if (statusTd) {
    statusTd.innerHTML = "";
    statusTd.append(taskStatusBadge({ ...task, status: nextStatus, is_overdue: false }));
  }
  if (workTd && cleanNote) {
    const n = document.createElement("div");
    n.className = "hint";
    n.textContent = "Note: " + cleanNote;
    workTd.append(n);
  }
  if (actionsTd) actionsTd.textContent = "-";
  showMessage("Task #" + task.id + " " + nextStatus + ".", "ok");
  try {
    const { data } = await api(
      "POST",
      "/tasks/" + task.id + (approve ? "/approve" : "/reject"),
      cleanNote ? { note: cleanNote } : {}
    );
    let text = "Task #" + task.id + " " + data.status + ".";
    if (approve && data.change_summary) text += " Applied change: " + data.change_summary + ".";
    showMessage(text, "ok");
    refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
    await loadTasks();
  }
}

function openForwardPanel(task) {
  const panel = $("task-action-panel");
  panel.innerHTML = "";
  panel.classList.remove("hidden");
  const head = document.createElement("div");
  head.className = "floor-head";
  const title = document.createElement("strong");
  title.textContent = "Forward task #" + task.id + ": " + task.title;
  head.append(title, actionButton("Close", "", closeTaskPanel));
  panel.append(head);
  const hint = document.createElement("p");
  hint.className = "hint";
  hint.textContent =
    "Choose an employee in your branch. After you forward, you are the task giver: you will get the work and any proposed change for approval.";
  panel.append(hint);

  const form = document.createElement("form");
  form.className = "inline-form";
  const emp = makeEmployeeField(task, "Forward to", store.user.id);
  form.append(emp.label);

  const noteLabel = document.createElement("label");
  noteLabel.textContent = "Note (optional) ";
  const noteInput = document.createElement("input");
  noteInput.placeholder = "What should the employee do?";
  noteLabel.append(noteInput);
  form.append(noteLabel);

  const timerLabel = document.createElement("label");
  timerLabel.textContent = "Timer in minutes (optional) ";
  const timerInput = document.createElement("input");
  timerInput.type = "number";
  timerInput.min = "1";
  timerLabel.append(timerInput);
  form.append(timerLabel);

  const submitBtn = document.createElement("button");
  submitBtn.type = "submit";
  submitBtn.textContent = "Forward task";
  form.append(submitBtn, actionButton("Cancel", "", closeTaskPanel));
  panel.append(form);

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const employeeId = Number(emp.input.value);
    if (!Number.isInteger(employeeId) || employeeId < 1) {
      showMessage("Choose an employee or type an employee ID.", "error");
      return;
    }
    const payload = { employee_id: employeeId };
    if (noteInput.value.trim()) payload.note = noteInput.value.trim();
    if (timerInput.value !== "") {
      const minutes = Number(timerInput.value);
      if (!Number.isInteger(minutes) || minutes < 1) {
        showMessage("Timer must be a whole number of minutes, 1 or more.", "error");
        return;
      }
      payload.timer_minutes = minutes;
    }
    try {
      clearMessage();
      const { data } = await api("POST", "/tasks/" + task.id + "/forward", payload);
      showMessage("Task #" + task.id + " forwarded to " + data.assignee_name + ".", "ok");
      closeTaskPanel();
      await refreshApp();
    } catch (err) {
      showMessage(err.message, "error");
    }
  });
}

function openCompletePanel(task) {
  const panel = $("task-action-panel");
  panel.innerHTML = "";
  panel.classList.remove("hidden");
  const head = document.createElement("div");
  head.className = "floor-head";
  const title = document.createElement("strong");
  title.textContent = "Complete task #" + task.id + ": " + task.title;
  head.append(title, actionButton("Close", "", closeTaskPanel));
  panel.append(head);
  const hint = document.createElement("p");
  hint.className = "hint";
  hint.textContent =
    "Describe what you did. If the work changes data, choose the change. It is not applied until " +
    (task.given_by_name || "the task giver") + " approves it.";
  panel.append(hint);

  const form = document.createElement("form");
  const topGrid = document.createElement("div");
  topGrid.className = "inline-form";

  const summaryLabel = document.createElement("label");
  summaryLabel.textContent = "What did you do? ";
  const summaryInput = document.createElement("input");
  summaryInput.required = true;
  summaryInput.placeholder = "For example: cut salary of Mohan by 2000";
  summaryLabel.append(summaryInput);
  topGrid.append(summaryLabel);

  const typeLabel = document.createElement("label");
  typeLabel.textContent = "Change to apply after approval ";
  const typeSelect = document.createElement("select");
  for (const [value, text] of [
    ["", "No data change (work only)"],
    ["update_salary", "Change salary"],
    ["update_branch", "Change branch settings"],
    ["update_employee", "Change employee details"],
    ["update_resource", "Update resource quantity"],
  ]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = text;
    typeSelect.append(option);
  }
  typeLabel.append(typeSelect);
  topGrid.append(typeLabel);
  form.append(topGrid);

  const fields = document.createElement("div");
  fields.className = "inline-form";
  form.append(fields);

  function textField(text, placeholder) {
    const input = document.createElement("input");
    input.type = "text";
    input.placeholder = placeholder;
    const label = document.createElement("label");
    label.textContent = text + " ";
    label.append(input);
    fields.append(label);
    return input;
  }

  function numberField(text, placeholder) {
    const input = document.createElement("input");
    input.type = "number";
    input.min = "0";
    input.placeholder = placeholder;
    const label = document.createElement("label");
    label.textContent = text + " ";
    label.append(input);
    fields.append(label);
    return input;
  }

  let changeBuilder = null;

  function renderChangeFields() {
    fields.innerHTML = "";
    changeBuilder = null;
    const action = typeSelect.value;
    if (!action) return;

    if (action === "update_salary") {
      const emp = makeEmployeeField(task, "Employee");
      fields.append(emp.label);
      const salaryInput = numberField("New salary", "For example: 18000");
      salaryInput.required = true;
      changeBuilder = () => {
        const employeeId = Number(emp.input.value);
        const salary = Number(salaryInput.value);
        if (!Number.isInteger(employeeId) || employeeId < 1) {
          throw new Error("Choose an employee or type an employee ID.");
        }
        if (salaryInput.value === "" || !Number.isFinite(salary) || salary < 0) {
          throw new Error("Enter the new salary (0 or more).");
        }
        return {
          change_action: "update_salary",
          change_payload: { employee_id: employeeId, new_salary: salary },
        };
      };
      return;
    }

    if (action === "update_resource") {
      const label = document.createElement("label");
      label.textContent = "Resource ";
      const resourceSelect = document.createElement("select");
      resourceSelect.required = true;
      resourceSelect.innerHTML = '<option value="">Loading resources...</option>';
      label.append(resourceSelect);
      fields.append(label);
      api("GET", "/resources?branch_id=" + task.branch_id)
        .then(({ data }) => {
          resourceSelect.innerHTML = "";
          if (!data.length) {
            const option = document.createElement("option");
            option.value = "";
            option.textContent = "No resources in this branch yet";
            resourceSelect.append(option);
            return;
          }
          for (const r of data) {
            const option = document.createElement("option");
            option.value = String(r.id);
            option.textContent =
              r.name + " (#" + r.id + ", now " + r.quantity + (r.unit ? " " + r.unit : "") + ")";
            resourceSelect.append(option);
          }
        })
        .catch((err) => showMessage(err.message, "error"));
      const quantityInput = numberField("New quantity", "For example: 20");
      quantityInput.required = true;
      changeBuilder = () => {
        const resourceId = Number(resourceSelect.value);
        if (!Number.isInteger(resourceId) || resourceId < 1) {
          throw new Error("Choose a resource in this branch.");
        }
        const quantity = Number(quantityInput.value);
        if (quantityInput.value === "" || !Number.isInteger(quantity) || quantity < 0) {
          throw new Error("Enter the new quantity (0 or more).");
        }
        return {
          change_action: "update_resource",
          change_payload: { resource_id: resourceId, quantity },
        };
      };
      return;
    }

    if (action === "update_branch") {
      const branchHint = document.createElement("p");
      branchHint.className = "hint";
      branchHint.textContent =
        "Branch: " + (task.branch_location || "#" + task.branch_id) +
        ". Leave a field empty to keep it as it is.";
      fields.append(branchHint);
      const locationInput = textField("New location", "Optional");
      changeBuilder = () => {
        const changes = {};
        if (locationInput.value.trim()) changes.location = locationInput.value.trim();
        if (!Object.keys(changes).length) {
          throw new Error("Fill the branch location to change.");
        }
        return { change_action: "update_branch", change_payload: { changes } };
      };
      return;
    }

    if (action === "update_employee") {
      const emp = makeEmployeeField(task, "Employee");
      fields.append(emp.label);
      const nameInput = textField("New name", "Optional");
      const roleInput = textField("New role", "Optional, for example staff");
      const salaryInput = numberField("New salary", "Optional");
      const emailInput = textField("New email", "Optional");
      changeBuilder = () => {
        const employeeId = Number(emp.input.value);
        if (!Number.isInteger(employeeId) || employeeId < 1) {
          throw new Error("Choose an employee or type an employee ID.");
        }
        const changes = {};
        if (nameInput.value.trim()) changes.name = nameInput.value.trim();
        if (roleInput.value.trim()) changes.role = roleInput.value.trim();
        if (emailInput.value.trim()) changes.email = emailInput.value.trim();
        if (salaryInput.value !== "") {
          const n = Number(salaryInput.value);
          if (!Number.isInteger(n) || n < 0) {
            throw new Error("Salary must be a whole number, 0 or more.");
          }
          changes.salary = n;
        }
        if (!Object.keys(changes).length) {
          throw new Error("Fill at least one employee field to change.");
        }
        return {
          change_action: "update_employee",
          change_payload: { employee_id: employeeId, changes },
        };
      };
    }
  }

  typeSelect.addEventListener("change", renderChangeFields);
  renderChangeFields();

  const actions = document.createElement("div");
  actions.className = "actions";
  const submitBtn = document.createElement("button");
  submitBtn.type = "submit";
  submitBtn.textContent = task.status === "rejected" ? "Submit new work" : "Submit work";
  actions.append(submitBtn, actionButton("Cancel", "", closeTaskPanel));
  form.append(actions);
  panel.append(form);

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const summary = summaryInput.value.trim();
    if (!summary) {
      showMessage("Say what you did for this task.", "error");
      return;
    }
    const payload = { summary };
    try {
      if (changeBuilder) Object.assign(payload, changeBuilder());
    } catch (err) {
      showMessage(err.message, "error");
      return;
    }
    try {
      clearMessage();
      const { data } = await api("POST", "/tasks/" + task.id + "/submit", payload);
      let text = "Work submitted for task #" + task.id + ".";
      if (data.change_summary) text += " Proposed change: " + data.change_summary + ".";
      text += " It is not applied until " + (data.given_by_name || "the task giver") + " approves it.";
      showMessage(text, "ok");
      closeTaskPanel();
      await refreshApp();
    } catch (err) {
      showMessage(err.message, "error");
    }
  });
}
