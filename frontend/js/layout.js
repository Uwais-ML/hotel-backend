import { $, actionButton, cell, clearMessage, formValues, isCeo, showMessage, api } from "./core.js";
import { loadAvailability } from "./availability.js";

let layoutFloors = [];

export async function loadLayout() {
  const container = $("layout-list");
  const select = $("layout-branch");
  $("layout-admin").classList.toggle("hidden", !isCeo());
  if (!select.value) {
    layoutFloors = [];
    container.innerHTML = '<p class="empty">Create a branch first.</p>';
    $("room-floor-select").innerHTML = "";
    return;
  }
  try {
    const { data } = await api("GET", "/branches/" + select.value + "/layout");
    layoutFloors = data.floors;
    renderLayout(data);
    renderFloorSelect();
  } catch (err) {
    container.innerHTML = "";
    showMessage(err.message, "error");
  }
}

function renderLayout(data) {
  const container = $("layout-list");
  container.innerHTML = "";
  if (!data.floors.length) {
    container.innerHTML = '<p class="empty">No floors yet for this branch.</p>';
    return;
  }
  for (const floor of data.floors) {
    const block = document.createElement("div");
    block.className = "floor-block";
    const head = document.createElement("div");
    head.className = "floor-head";
    const title = document.createElement("strong");
    title.textContent = "Floor " + floor.floor_number + " - " + floor.name;
    head.append(title);
    if (isCeo()) {
      const actions = document.createElement("span");
      actions.className = "actions";
      actions.append(
        actionButton("Rename", "", () => editFloor(floor)),
        actionButton("Delete", "danger", () => deleteFloor(floor))
      );
      head.append(actions);
    }
    block.append(head);
    if (!floor.rooms.length) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "No rooms on this floor.";
      block.append(empty);
    } else {
      const table = document.createElement("table");
      table.innerHTML =
        "<thead><tr><th>ID</th><th>Room</th><th>Type</th><th>Facilities</th><th>Packages</th><th>Notes</th>" +
        (isCeo() ? "<th>Actions</th>" : "") +
        "</tr></thead>";
      const tbody = document.createElement("tbody");
      for (const room of floor.rooms) {
        const tr = document.createElement("tr");
        tr.append(
          cell(room.id),
          cell(room.room_number),
          cell(room.room_type),
          cell(room.facilities.join(", ") || "-"),
          cell(room.packages.join(", ") || "-"),
          cell(room.notes)
        );
        if (isCeo()) {
          const td = document.createElement("td");
          td.className = "actions";
          td.append(
            actionButton("Edit", "", () => editRoom(room)),
            actionButton("Delete", "danger", () => deleteRoom(room))
          );
          tr.append(td);
        }
        tbody.append(tr);
      }
      table.append(tbody);
      block.append(table);
    }
    container.append(block);
  }
}

function renderFloorSelect() {
  const select = $("room-floor-select");
  const previous = select.value;
  select.innerHTML = "";
  for (const floor of layoutFloors) {
    const option = document.createElement("option");
    option.value = String(floor.id);
    option.textContent = "Floor " + floor.floor_number + " - " + floor.name;
    select.append(option);
  }
  if (previous && layoutFloors.some((f) => String(f.id) === previous)) {
    select.value = previous;
  }
}

function splitTags(value) {
  return value.split(",").map((item) => item.trim()).filter(Boolean);
}

async function refreshLayoutAndAvailability() {
  await loadLayout();
  await loadAvailability();
}

$("layout-branch").addEventListener("change", () => refreshLayoutAndAvailability());
$("layout-refresh-btn").addEventListener("click", () => refreshLayoutAndAvailability());

$("floor-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const values = formValues(e.target);
  const payload = {
    branch_id: Number($("layout-branch").value),
    floor_number: Number(values.floor_number),
  };
  if (values.name) payload.name = values.name;
  try {
    clearMessage();
    await api("POST", "/floors", payload);
    e.target.reset();
    showMessage("Floor added.", "ok");
    await refreshLayoutAndAvailability();
  } catch (err) {
    showMessage(err.message, "error");
  }
});

$("room-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const values = formValues(e.target);
  const payload = {
    floor_id: Number(values.floor_id),
    room_number: values.room_number,
    room_type: values.room_type || "normal",
    facilities: splitTags(values.facilities || ""),
    packages: splitTags(values.packages || ""),
  };
  if (values.notes) payload.notes = values.notes;
  try {
    clearMessage();
    await api("POST", "/rooms", payload);
    e.target.reset();
    showMessage("Room added.", "ok");
    await refreshLayoutAndAvailability();
  } catch (err) {
    showMessage(err.message, "error");
  }
});

async function editFloor(floor) {
  const number = window.prompt("Floor number (leave empty to keep):", String(floor.floor_number));
  if (number === null) return;
  const name = window.prompt("Floor name (leave empty to keep):", floor.name);
  if (name === null) return;
  const payload = {};
  if (number.trim()) payload.floor_number = Number(number);
  if (name.trim()) payload.name = name.trim();
  await saveLayoutChange("PATCH", "/floors/" + floor.id, payload);
}

async function deleteFloor(floor) {
  if (!window.confirm("Delete floor " + floor.floor_number + " (" + floor.name + ")?")) return;
  await saveLayoutChange("DELETE", "/floors/" + floor.id, undefined);
}

async function editRoom(room) {
  const number = window.prompt("Room number (leave empty to keep):", room.room_number);
  if (number === null) return;
  const type = window.prompt("Room type (leave empty to keep):", room.room_type);
  if (type === null) return;
  const facilities = window.prompt("Facilities, comma separated (leave empty to keep):", room.facilities.join(", "));
  if (facilities === null) return;
  const packages = window.prompt("Packages, comma separated (leave empty to keep):", room.packages.join(", "));
  if (packages === null) return;
  const notes = window.prompt("Notes (leave empty to keep):", room.notes || "");
  if (notes === null) return;
  const payload = {};
  if (number.trim()) payload.room_number = number.trim();
  if (type.trim()) payload.room_type = type.trim();
  if (facilities.trim()) payload.facilities = splitTags(facilities);
  if (packages.trim()) payload.packages = splitTags(packages);
  if (notes.trim()) payload.notes = notes.trim();
  if (!Object.keys(payload).length) return;
  await saveLayoutChange("PATCH", "/rooms/" + room.id, payload);
}

async function deleteRoom(room) {
  if (!window.confirm("Delete room " + room.room_number + "?")) return;
  await saveLayoutChange("DELETE", "/rooms/" + room.id, undefined);
}

async function saveLayoutChange(method, path, payload) {
  try {
    clearMessage();
    await api(method, path, payload);
    showMessage("Layout saved.", "ok");
    await refreshLayoutAndAvailability();
  } catch (err) {
    showMessage(err.message, "error");
  }
}
