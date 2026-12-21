import { $, actionButton, addOptionalNumber, applyChange, cell, dropEmpty, formValues, refreshApp, showMessage, statusBadge, api } from "./core.js";

export async function loadStays() {
  const container = $("stays-list");
  try {
    const status = $("stay-status-filter").value;
    const path = status ? "/stays?status=" + encodeURIComponent(status) : "/stays";
    const { data } = await api("GET", path);
    container.innerHTML = "";
    if (!data.length) {
      container.innerHTML = '<p class="empty">No stays to show.</p>';
      return;
    }
    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th>ID</th><th>Customer</th><th>Branch</th><th>Check in</th><th>Check out</th><th>Room</th><th>Status</th><th>Actions</th></tr></thead>";
    const tbody = document.createElement("tbody");
    for (const s of data) {
      const tr = document.createElement("tr");
      const room = [s.room_type, s.room_number].filter(Boolean).join(" ") + (s.floor_name ? " - " + s.floor_name : "");
      tr.append(
        cell(s.id),
        cell(s.customer_name + " (#" + s.customer_id + ")"),
        cell(s.branch_id),
        cell(s.check_in_date),
        cell(s.check_out_date),
        cell(room || "-")
      );
      const statusTd = document.createElement("td");
      statusTd.append(statusBadge(s.status));
      tr.append(statusTd);
      const td = document.createElement("td");
      td.className = "actions";
      if (s.can_check_in) td.append(actionButton("Check in", "", () => checkInStay(s)));
      if (s.can_check_out) td.append(actionButton("Check out", "", () => checkOutStay(s)));
      td.append(
        actionButton("Edit", "", () => editStay(s)),
        actionButton("Delete", "danger", () => deleteStay(s))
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

async function checkInStay(stay) {
  try {
    const res = await applyChange("POST", "/stays/" + stay.id + "/check-in");
    if (!res || res.cancelled) return;
    if (res.status !== 202) {
      const data = res.data;
      showMessage(
        "Guest " + data.customer_name + " checked in to room " + (data.room_number || "-") + ".",
        "ok"
      );
    }
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
}

async function checkOutStay(stay) {
  if (!window.confirm("Check out " + stay.customer_name + " from room " + (stay.room_number || "-") + "?")) return;
  try {
    const res = await applyChange("POST", "/stays/" + stay.id + "/check-out");
    if (!res || res.cancelled) return;
    if (res.status !== 202) {
      const data = res.data;
      showMessage("Guest " + data.customer_name + " checked out. You can now give feedback.", "ok");
    }
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
}

$("stay-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const payload = formValues(form);
  addOptionalNumber(payload, "customer_id");
  addOptionalNumber(payload, "branch_id");
  dropEmpty(payload);
  try {
    const res = await applyChange("POST", "/stays", payload);
    if (!res || res.cancelled) return;
    form.reset();
    if (res.status !== 202) showMessage("Stay created.", "ok");
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
});

async function editStay(stay) {
  const checkIn = window.prompt("New check in date YYYY-MM-DD (leave empty to keep):", "");
  if (checkIn === null) return;
  const checkOut = window.prompt("New check out date YYYY-MM-DD (leave empty to keep):", "");
  if (checkOut === null) return;
  const roomType = window.prompt("New room type (leave empty to keep):", "");
  if (roomType === null) return;
  const roomNumber = window.prompt("New room number (leave empty to keep):", "");
  if (roomNumber === null) return;

  const payload = {};
  if (checkIn.trim()) payload.check_in_date = checkIn.trim();
  if (checkOut.trim()) payload.check_out_date = checkOut.trim();
  if (roomType.trim()) payload.room_type = roomType.trim();
  if (roomNumber.trim()) payload.room_number = roomNumber.trim();
  if (!Object.keys(payload).length) return;
  try {
    const res = await applyChange("PATCH", "/stays/" + stay.id, payload);
    if (!res || res.cancelled) return;
    if (res.status !== 202) showMessage("Stay saved.", "ok");
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
}

async function deleteStay(stay) {
  if (!window.confirm("Delete stay " + stay.id + " of " + stay.customer_name + "?")) return;
  try {
    const res = await applyChange("DELETE", "/stays/" + stay.id);
    if (!res || res.cancelled) return;
    if (res.status !== 202) showMessage("Stay deleted.", "ok");
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
}


$("stay-status-filter").addEventListener("change", () => loadStays());
