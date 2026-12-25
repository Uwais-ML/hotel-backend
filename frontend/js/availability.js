// New booking page: availability board with clickable room tiles, guests and Aadhaar OCR.

import {
  $,
  actionButton,
  api,
  applyChange,
  clearMessage,
  el,
  formValues,
  refreshApp,
  showMessage,
} from "./core.js";
import { extractAadhaarLocally } from "./local_ocr.js";

export function defaultDates() {
  const checkIn = $("availability-check-in");
  const checkOut = $("availability-check-out");
  if (!checkIn || !checkOut || (checkIn.value && checkOut.value)) return;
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

async function loadCategories(branchId) {
  const select = $("availability-room-type");
  const previous = select.value;
  select.innerHTML = '<option value="">All categories</option>';
  if (!branchId) return;
  try {
    const { data } = await api("GET", "/branches/" + branchId + "/room-categories");
    for (const c of data) {
      const option = el("option", "", c.name);
      option.value = c.name;
      select.append(option);
    }
    if (previous && data.some((c) => c.name === previous)) select.value = previous;
  } catch {
    // The form still works with "All categories".
  }
}

export async function loadAvailability() {
  const form = $("availability-form");
  const summary = $("availability-summary");
  const board = $("availability-board");
  const branchId = $("availability-branch").value;
  await loadCategories(branchId);
  if (!branchId) {
    summary.textContent = "Create a branch and rooms first.";
    board.innerHTML = "";
    return;
  }
  const values = formValues(form);
  if (!values.check_in_date || !values.check_out_date) {
    summary.textContent = "Pick a branch and dates to check rooms.";
    board.innerHTML = "";
    return;
  }
  const params = new URLSearchParams({
    branch_id: branchId,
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
    board.innerHTML = "";
    showMessage(err.message, "error");
  }
}

function renderAvailability() {
  const data = availabilityData;
  if (!data) return;
  const summary = $("availability-summary");
  const board = $("availability-board");
  summary.textContent =
    data.available_count + " of " + data.total_rooms + " rooms available from " +
    data.check_in_date + " to " + data.check_out_date + " at " + data.branch_location + ".";
  board.innerHTML = "";
  if (!data.rooms.length) {
    board.innerHTML = '<p class="empty">No rooms match. A CEO can add rooms and categories on the Rooms page.</p>';
    updateBookingPanel();
    return;
  }
  const floors = new Map();
  for (const room of data.rooms) {
    const key = room.floor_id;
    if (!floors.has(key)) {
      floors.set(key, { name: "Floor " + room.floor_number + " - " + room.floor_name, rooms: [] });
    }
    floors.get(key).rooms.push(room);
  }
  for (const floor of floors.values()) {
    const block = el("div", "floor-block");
    block.append(el("div", "floor-title", floor.name));
    const grid = el("div", "room-grid");
    for (const room of floor.rooms) {
      const tile = document.createElement("button");
      tile.type = "button";
      const selected = selectedRoomIds.has(room.id);
      const locked = Boolean(room.locked);
      const offClass = locked ? "locked" : "occupied";
      tile.className = "room-tile " + (room.available ? (selected ? "selected" : "available") : offClass);
      tile.append(el("span", "tile-number", room.room_number));
      tile.append(el("span", "tile-type", room.room_type));
      const status = el("span", "tile-status");
      const dot = el("i", "dot " + (room.available ? (selected ? "selected" : "available") : offClass));
      let text = room.available ? (selected ? "Selected" : "Free") : "Booked";
      if (!room.available && room.booked_by.length) {
        text = "Booked - " + room.booked_by[0].customer_name;
      }
      if (locked) {
        text = "Locked - " + (room.lock.locked_by_type === "ceo" ? "CEO" : room.lock.locked_by_name);
      }
      status.append(dot, el("span", "", text));
      tile.append(status);
      tile.title = room.available
        ? (selected ? "Click to unselect" : "Click to select this room")
        : "Click to open the room page";
      tile.addEventListener("click", () => {
        if (room.available) {
          if (selectedRoomIds.has(room.id)) selectedRoomIds.delete(room.id);
          else selectedRoomIds.add(room.id);
          renderAvailability();
        } else {
          location.hash = "#/room/" + room.id;
        }
      });
      grid.append(tile);
    }
    block.append(grid);
    board.append(block);
  }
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

$("availability-branch").addEventListener("change", () => {
  selectedRoomIds.clear();
  $("booking-guests").innerHTML = "";
  $("booking-panel").classList.add("hidden");
  loadAvailability();
});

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

  const uploadWrap = document.createElement("div");
  uploadWrap.className = "guest-upload";
  const fileInput = document.createElement("input");
  fileInput.type = "file";
  fileInput.accept = "image/*";
  fileInput.className = "hidden";
  fileInput.setAttribute("aria-label", "Aadhaar card image");
  const uploadBtn = actionButton("Upload Aadhaar card", "", () => fileInput.click());
  const fileHint = document.createElement("span");
  fileHint.className = "hint guest-file-name";
  fileHint.textContent = "JPG, PNG or WEBP, up to 8 MB";
  uploadWrap.append(uploadBtn, fileInput, fileHint);
  row.append(uploadWrap);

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
    // Clear the picker so choosing the same file again still starts an upload.
    fileInput.value = "";
    if (!file) return;
    fileHint.textContent = file.name;
    const fail = (text) => {
      status.className = "hint guest-ocr-status warn-text";
      status.textContent = text;
      showMessage(text, "error");
    };
    if (file.type && !file.type.startsWith("image/")) {
      fail("Choose an image file (JPG, PNG or WEBP) of the Aadhaar card.");
      return;
    }
    if (file.size > 8 * 1024 * 1024) {
      fail("The image is too large. Use an image below 8 MB.");
      return;
    }
    status.className = "hint guest-ocr-status";
    status.textContent = "Scanning Aadhaar card on your device...";
    try {
      const data = await extractAadhaarLocally(file, (msg) => {
        status.textContent = msg;
      });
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
      fail("Could not run local OCR: " + err.message + " Please type the details yourself.");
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
    const res = await applyChange("POST", "/bookings", payload);
    if (!res || res.cancelled) return;
    if (res.status !== 202) {
      const data = res.data;
      showMessage(
        "Booking " + data.code + " saved for " + data.rooms.length + " room(s) and " + data.guests.length +
          " guest(s). Check-in is pending until the guest arrives.",
        "ok"
      );
    }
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
