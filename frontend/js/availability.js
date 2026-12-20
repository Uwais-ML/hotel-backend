import { $, actionButton, cell, clearMessage, formValues, refreshApp, showMessage, statusLabel, uploadFile, api } from "./core.js";

export function defaultDates() {
  const checkIn = $("availability-check-in");
  const checkOut = $("availability-check-out");
  if (checkIn.value && checkOut.value) return;
  const fmt = (d) =>
    d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  const today = new Date();
  const tomorrow = new Date(today.getTime() + 24 * 60 * 60 * 1000);
  checkIn.value = fmt(today);
  checkOut.value = fmt(tomorrow);
}

let availabilityData = null;
let selectedRoomIds = new Set();
let bookingSaving = false;

export async function loadAvailability() {
  const form = $("availability-form");
  const summary = $("availability-summary");
  if (!$("availability-branch").value) {
    summary.textContent = "Create a branch and rooms first.";
    $("availability-list").innerHTML = "";
    return;
  }
  const values = formValues(form);
  if (!values.check_in_date || !values.check_out_date) {
    summary.textContent = "Pick a branch and dates to check rooms.";
    $("availability-list").innerHTML = "";
    return;
  }
  const params = new URLSearchParams({
    branch_id: values.branch_id,
    check_in_date: values.check_in_date,
    check_out_date: values.check_out_date,
  });
  if (values.room_type) params.set("room_type", values.room_type);
  try {
    const { data } = await api("GET", "/availability?" + params.toString());
    availabilityData = data;
    const availableIds = new Set(data.rooms.filter((room) => room.available).map((room) => room.id));
    selectedRoomIds = new Set([...selectedRoomIds].filter((id) => availableIds.has(id)));
    renderAvailability();
  } catch (err) {
    summary.textContent = "";
    $("availability-list").innerHTML = "";
    showMessage(err.message, "error");
  }
}

function renderAvailability() {
  const data = availabilityData;
  if (!data) return;
  const summary = $("availability-summary");
  const container = $("availability-list");
  summary.textContent =
    data.available_count + " of " + data.total_rooms + " rooms available from " +
    data.check_in_date + " to " + data.check_out_date + " at " + data.branch_location + ".";
  container.innerHTML = "";
  if (!data.rooms.length) {
    container.innerHTML = '<p class="empty">This branch has no rooms yet. A CEO can add them in the hotel layout.</p>';
    updateBookingPanel();
    return;
  }
  const table = document.createElement("table");
  table.innerHTML =
    "<thead><tr><th>Pick</th><th>Floor</th><th>Room</th><th>Type</th><th>Facilities</th><th>Packages</th><th>Status</th><th>History</th></tr></thead>";
  const tbody = document.createElement("tbody");
  for (const room of data.rooms) {
    const tr = document.createElement("tr");
    const pickTd = document.createElement("td");
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "room-check";
    checkbox.disabled = !room.available;
    checkbox.checked = selectedRoomIds.has(room.id);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) selectedRoomIds.add(room.id);
      else selectedRoomIds.delete(room.id);
      updateBookingPanel();
    });
    pickTd.append(checkbox);
    tr.append(
      pickTd,
      cell(room.floor_name),
      cell(room.room_number),
      cell(room.room_type),
      cell(room.facilities.join(", ") || "-"),
      cell(room.packages.join(", ") || "-")
    );
    const statusTd = document.createElement("td");
    if (room.available) {
      const badge = document.createElement("span");
      badge.className = "badge accepted";
      badge.textContent = "Available";
      statusTd.append(badge);
    } else {
      const badge = document.createElement("span");
      badge.className = "badge declined";
      badge.textContent = "Booked";
      statusTd.append(badge);
      const who = room.booked_by
        .map((b) => b.customer_name + " (" + b.check_in_date + " to " + b.check_out_date + ")")
        .join("; ");
      const info = document.createElement("div");
      info.className = "hint";
      info.textContent = who;
      statusTd.append(info);
    }
    tr.append(statusTd);
    const historyTd = document.createElement("td");
    historyTd.append(actionButton("History", "", () => loadRoomHistory(room)));
    tr.append(historyTd);
    tbody.append(tr);
  }
  table.append(tbody);
  container.append(table);
  updateBookingPanel();
}

function updateBookingPanel() {
  const panel = $("booking-panel");
  const count = selectedRoomIds.size;
  if (!availabilityData || count === 0) {
    panel.classList.add("hidden");
    return;
  }
  panel.classList.remove("hidden");
  const rooms = availabilityData.rooms
    .filter((room) => selectedRoomIds.has(room.id))
    .map((room) => room.room_number + " (" + room.floor_name + ")");
  $("booking-panel-info").textContent =
    count + " room(s) selected: " + rooms.join(", ") + " for " +
    availabilityData.check_in_date + " to " + availabilityData.check_out_date +
    ". Add one guest row for every customer who will stay.";
  if (!$("booking-guests").children.length) addGuestRow();
}

$("availability-form").addEventListener("submit", (e) => {
  e.preventDefault();
  selectedRoomIds.clear();
  $("booking-guests").innerHTML = "";
  $("booking-panel").classList.add("hidden");
  clearMessage();
  loadAvailability();
});

async function loadRoomHistory(room) {
  try {
    const { data } = await api("GET", "/rooms/" + room.id + "/history");
    const panel = $("room-history-panel");
    panel.innerHTML = "";
    panel.classList.remove("hidden");
    const head = document.createElement("div");
    head.className = "floor-head";
    const title = document.createElement("strong");
    title.textContent =
      "Room " + data.room.room_number + " (" + data.room.room_type + ", " + data.room.floor_name + ") - guest history";
    head.append(
      title,
      actionButton("Close", "", () => {
        panel.classList.add("hidden");
        panel.innerHTML = "";
      })
    );
    panel.append(head);
    if (!data.history.length) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "No customers have stayed in this room yet.";
      panel.append(empty);
      return;
    }
    const table = document.createElement("table");
    table.innerHTML =
      "<thead><tr><th>Customer</th><th>Phone</th><th>Check in</th><th>Check out</th><th>Status</th><th>Review</th></tr></thead>";
    const tbody = document.createElement("tbody");
    for (const h of data.history) {
      const tr = document.createElement("tr");
      tr.append(
        cell(h.customer_name + " (#" + h.customer_id + ")"),
        cell(h.customer_phone),
        cell(h.check_in_date),
        cell(h.check_out_date),
        cell(statusLabel(h.status)),
        cell(h.customer_review)
      );
      tbody.append(tr);
    }
    table.append(tbody);
    panel.append(table);
  } catch (err) {
    showMessage(err.message, "error");
  }
}


function addGuestRow() {
  const container = $("booking-guests");
  const row = document.createElement("div");
  row.className = "guest-row";

  const head = document.createElement("div");
  head.className = "floor-head";
  const title = document.createElement("strong");
  title.textContent = "Guest " + (container.children.length + 1);
  head.append(
    title,
    actionButton("Remove", "danger", () => {
      if (container.children.length === 1) {
        showMessage("Keep at least one guest.", "error");
        return;
      }
      row.remove();
      renumberGuests();
    })
  );
  row.append(head);

  const fileLabel = document.createElement("label");
  fileLabel.textContent = "Aadhaar card image ";
  const fileInput = document.createElement("input");
  fileInput.type = "file";
  fileInput.accept = "image/*";
  fileLabel.append(fileInput);
  row.append(fileLabel);

  const status = document.createElement("div");
  status.className = "hint guest-ocr-status";
  row.append(status);

  const grid = document.createElement("div");
  grid.className = "inline-form guest-fields";
  for (const [key, labelText, type] of [
    ["name", "Name", "text"],
    ["aadhaar_number", "Aadhaar number", "text"],
    ["phone_number", "Phone number", "tel"],
    ["email", "Email (optional)", "email"],
  ]) {
    const label = document.createElement("label");
    label.textContent = labelText + " ";
    const input = document.createElement("input");
    input.type = type;
    input.dataset.field = key;
    if (key === "aadhaar_number") input.inputMode = "numeric";
    if (key !== "email") input.required = true;
    label.append(input);
    grid.append(label);
  }
  row.append(grid);
  container.append(row);

  fileInput.addEventListener("change", async () => {
    const file = fileInput.files && fileInput.files[0];
    if (!file) return;
    status.className = "hint guest-ocr-status";
    status.textContent = "Reading the Aadhaar card...";
    try {
      const data = await uploadFile("/bookings/extract-aadhaar", file);
      const nameInput = row.querySelector('[data-field="name"]');
      const aadhaarInput = row.querySelector('[data-field="aadhaar_number"]');
      if (data.name) nameInput.value = data.name;
      if (data.aadhaar_number) aadhaarInput.value = data.aadhaar_number;
      if (data.extracted) {
        status.className = "hint guest-ocr-status ok-text";
        status.textContent = data.message;
      } else {
        status.className = "hint guest-ocr-status warn-text";
        status.textContent = data.message;
      }
    } catch (err) {
      status.className = "hint guest-ocr-status warn-text";
      status.textContent = "Could not read the card: " + err.message + " Please type the details yourself.";
    }
  });
}

function renumberGuests() {
  $("booking-guests").querySelectorAll(".guest-row").forEach((row, index) => {
    row.querySelector("strong").textContent = "Guest " + (index + 1);
  });
}

$("add-guest-btn").addEventListener("click", addGuestRow);

$("close-booking-btn").addEventListener("click", () => closeBookingPanel());

function closeBookingPanel() {
  $("booking-panel").classList.add("hidden");
  $("booking-guests").innerHTML = "";
  $("booking-notes").value = "";
  selectedRoomIds.clear();
  if (availabilityData) renderAvailability();
}

$("confirm-booking-btn").addEventListener("click", async () => {
  if (bookingSaving) return;
  if (!availabilityData || selectedRoomIds.size === 0) {
    showMessage("Select at least one room first.", "error");
    return;
  }
  const rows = [...$("booking-guests").querySelectorAll(".guest-row")];
  if (!rows.length) {
    showMessage("Add at least one guest.", "error");
    return;
  }
  const guests = [];
  for (let i = 0; i < rows.length; i++) {
    const get = (key) => rows[i].querySelector('[data-field="' + key + '"]').value.trim();
    const guest = { name: get("name"), aadhaar_number: get("aadhaar_number"), phone_number: get("phone_number") };
    if (!guest.name || !guest.aadhaar_number || !guest.phone_number) {
      showMessage("Enter name, Aadhaar number and phone number for guest " + (i + 1) + ".", "error");
      return;
    }
    const email = get("email");
    if (email) guest.email = email;
    guests.push(guest);
  }
  const payload = {
    branch_id: Number(availabilityData.branch_id),
    check_in_date: availabilityData.check_in_date,
    check_out_date: availabilityData.check_out_date,
    room_ids: [...selectedRoomIds],
    guests,
  };
  const notes = $("booking-notes").value.trim();
  if (notes) payload.notes = notes;

  bookingSaving = true;
  $("confirm-booking-btn").disabled = true;
  try {
    clearMessage();
    const { data } = await api("POST", "/bookings", payload);
    showMessage(
      "Booking " + data.code + " saved for " + data.rooms.length + " room(s) and " + data.guests.length +
        " guest(s). Check-in is pending until the guest arrives.",
      "ok"
    );
    closeBookingPanel();
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
    await loadAvailability();
  } finally {
    bookingSaving = false;
    $("confirm-booking-btn").disabled = false;
  }
});
