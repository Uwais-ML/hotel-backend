// Rooms page: theater-like room board, room detail page and CEO layout tools.

import {
  $,
  actionButton,
  api,
  applyChange,
  clearMessage,
  el,
  formValues,
  hasAnyPermission,
  isCeo,
  formatWhen,
  showMessage,
  statusLabel,
  store,
  todayString,
} from "./core.js";

function canEditLayout() {
  return hasAnyPermission(
    "POST /rooms",
    "POST /rooms/bulk",
    "PATCH /rooms/{room_id}",
    "DELETE /rooms/{room_id}",
    "POST /floors",
    "PATCH /floors/{floor_id}",
    "DELETE /floors/{floor_id}",
    "POST /branches/{branch_id}/room-categories",
    "PATCH /room-categories/{category_id}",
    "DELETE /room-categories/{category_id}"
  );
}

let availabilityByRoom = {};
let boardFloors = [];
let boardCategories = [];
let currentRoom = null;
let historySearchTimer = null;

function openLayoutDrawer() {
  const backdrop = $("layout-admin");
  if (!backdrop || !canEditLayout()) return;
  backdrop.classList.remove("hidden");
  backdrop.setAttribute("aria-hidden", "false");
  document.addEventListener("keydown", onLayoutDrawerKey);
}

function closeLayoutDrawer() {
  const backdrop = $("layout-admin");
  if (!backdrop) return;
  backdrop.classList.add("hidden");
  backdrop.setAttribute("aria-hidden", "true");
  document.removeEventListener("keydown", onLayoutDrawerKey);
}

function onLayoutDrawerKey(e) {
  if (e.key === "Escape") closeLayoutDrawer();
}

function formatFloorParts(floor) {
  const num = floor.floor_number;
  const rawName = (floor.name || "").trim();
  const redundant =
    !rawName ||
    rawName.toLowerCase() === ("floor " + num).toLowerCase() ||
    rawName === String(num);
  return {
    primary: "Floor " + num,
    secondary: redundant ? "" : rawName,
    inline: redundant ? "Floor " + num : "Floor " + num + " · " + rawName,
  };
}

// ---------------------------------------------------------------------------
// Rooms page: key-rack board + layout drawer
// ---------------------------------------------------------------------------

export async function loadRooms() {
  const board = $("room-board");
  const branchId = $("layout-branch").value;
  const manageBtn = $("layout-manage-btn");
  if (manageBtn) manageBtn.classList.toggle("hidden", !canEditLayout());
  if (!canEditLayout()) closeLayoutDrawer();

  const dateEl = $("room-board-date");
  if (dateEl) {
    dateEl.textContent = new Date().toLocaleDateString(undefined, {
      weekday: "short",
      day: "numeric",
      month: "short",
    });
  }

  if (!branchId) {
    boardFloors = [];
    boardCategories = [];
    availabilityByRoom = {};
    board.innerHTML = '<p class="empty">No branch selected.</p>';
    updateCounts(0, 0, 0);
    $("category-list").innerHTML = "";
    $("room-floor-select").innerHTML = "";
    fillCategorySelects([]);
    return;
  }
  try {
    const { data: layout } = await api("GET", "/branches/" + branchId + "/layout");
    store.layout = layout;
    boardFloors = layout.floors;
    boardCategories = layout.categories || [];
    const { data: availability } = await api(
      "GET",
      "/availability?branch_id=" + branchId +
        "&check_in_date=" + todayString(0) + "&check_out_date=" + todayString(1)
    );
    availabilityByRoom = {};
    for (const room of availability.rooms) availabilityByRoom[room.id] = room;
    renderBoard();
    renderAdmin(layout);
  } catch (err) {
    board.innerHTML = "";
    showMessage(err.message, "error");
  }
}

function updateCounts(available, occupied, locked) {
  const a = $("count-available");
  const o = $("count-occupied");
  const l = $("count-locked");
  if (a) a.textContent = String(available);
  if (o) o.textContent = String(occupied);
  if (l) l.textContent = String(locked);
}

function fillCategorySelects(categories, branchId) {
  const filter = $("room-category-filter");
  const previous = filter.value;
  filter.innerHTML = '<option value="">All categories</option>';
  for (const c of categories) {
    const option = el("option", "", c.name);
    option.value = c.name;
    filter.append(option);
  }
  if (previous && categories.some((c) => c.name === previous)) filter.value = previous;

  const roomSelect = $("room-category-select");
  const roomPrevious = roomSelect.value;
  roomSelect.innerHTML = "";
  if (!categories.length) {
    const option = el("option", "", "Add a category first");
    option.value = "";
    roomSelect.append(option);
  }
  for (const c of categories) {
    const option = el("option", "", c.name);
    option.value = c.name;
    roomSelect.append(option);
  }
  if (roomPrevious && categories.some((c) => c.name === roomPrevious)) {
    roomSelect.value = roomPrevious;
  }

}

function tile(room, options) {
  const tile = document.createElement("button");
  tile.type = "button";
  tile.className = "room-tile " + (options.className || "");
  tile.title = "Room " + room.room_number + " — " + room.room_type + " (" + options.statusText + ")";
  tile.append(el("span", "tile-number", room.room_number));
  tile.append(el("span", "tile-type", room.room_type));
  const status = el("span", "tile-status");
  status.append(el("span", "", options.statusText || ""));
  tile.append(status);
  tile.addEventListener("click", () => {
    if (options.onClick) options.onClick(room);
  });
  return tile;
}

function renderBoard() {
  const board = $("room-board");
  board.innerHTML = "";
  const category = $("room-category-filter").value;
  const term = $("room-search").value.trim().toLowerCase();
  let shown = 0;
  let availableCount = 0;
  let occupiedCount = 0;
  let lockedCount = 0;

  for (const floor of boardFloors) {
    const parts = formatFloorParts(floor);
    const rooms = floor.rooms.filter((room) => {
      if (category && room.room_type !== category) return false;
      if (term) {
        const hay = (room.room_number + " " + room.room_type + " " + parts.inline).toLowerCase();
        if (!hay.includes(term)) return false;
      }
      return true;
    });
    if (!rooms.length) continue;
    shown += rooms.length;

    const row = el("div", "rack-row");
    const label = el("div", "rack-label");
    label.append(el("span", "rack-floor-num", parts.primary));
    if (parts.secondary) label.append(el("span", "rack-floor-name", parts.secondary));

    const grid = el("div", "room-grid rack-tiles");
    for (const room of rooms) {
      const info = availabilityByRoom[room.id];
      const locked = Boolean(info && info.locked);
      const occupied = info ? !info.available && !locked : false;
      if (locked) lockedCount += 1;
      else if (occupied) occupiedCount += 1;
      else availableCount += 1;

      const guest = occupied && info.booked_by.length ? info.booked_by[0].customer_name : "";
      let statusText = occupied ? (guest || "Occupied") : "Available";
      if (locked) {
        statusText = "Locked · " + lockOwner(info.lock);
      }
      grid.append(
        tile(room, {
          className: locked ? "locked" : occupied ? "occupied" : "available",
          statusText,
          onClick: () => {
            location.hash = "#/room/" + room.id;
          },
        })
      );
    }
    row.append(label, grid);
    board.append(row);
  }
  updateCounts(availableCount, occupiedCount, lockedCount);
  if (!shown) {
    board.innerHTML = '<p class="empty">No rooms match.</p>';
  }
}

function lockOwner(lock) {
  if (!lock) return "Locked";
  return lock.locked_by_type === "ceo" ? "CEO" : lock.locked_by_name || "Staff";
}

function renderAdmin(layout) {
  fillCategorySelects(layout.categories || [], layout.branch_id);
  $("layout-category-branch").textContent = layout.location || "";
  const list = $("category-list");
  list.innerHTML = "";
  if (!layout.categories.length) {
    list.innerHTML = '<p class="empty">No categories yet.</p>';
  }
  const roomCounts = {};
  for (const floor of layout.floors) {
    for (const room of floor.rooms) {
      roomCounts[room.room_type] = (roomCounts[room.room_type] || 0) + 1;
    }
  }
  for (const category of layout.categories) {
    const item = el("div", "category-item");
    const text = el("div");
    text.append(el("strong", "", category.name));
    if (category.description) text.append(el("span", "hint", " · " + category.description));
    const count = roomCounts[category.name] || 0;
    text.append(el("span", "hint", " · " + count));
    const actions = el("div", "actions");
    actions.append(
      actionButton("Rename", "btn-subtle", () => editCategory(category)),
      actionButton("Delete", "danger btn-subtle", () => deleteCategory(category))
    );
    item.append(text, actions);
    list.append(item);
  }

  const floorSelect = $("room-floor-select");
  const previousFloor = floorSelect.value;
  floorSelect.innerHTML = "";
  for (const floor of layout.floors) {
    const parts = formatFloorParts(floor);
    const option = el("option", "", parts.inline);
    option.value = String(floor.id);
    floorSelect.append(option);
  }
  if (previousFloor && layout.floors.some((f) => String(f.id) === previousFloor)) {
    floorSelect.value = previousFloor;
  }
}

$("layout-branch").addEventListener("change", () => {
  clearMessage();
  loadRooms();
});
$("layout-refresh-btn").addEventListener("click", () => {
  clearMessage();
  loadRooms();
});
const manageBtn = $("layout-manage-btn");
if (manageBtn) manageBtn.addEventListener("click", openLayoutDrawer);
const drawerCloseBtn = $("layout-drawer-close");
if (drawerCloseBtn) drawerCloseBtn.addEventListener("click", closeLayoutDrawer);
const drawerBackdrop = $("layout-admin");
if (drawerBackdrop) {
  drawerBackdrop.addEventListener("click", (e) => {
    if (e.target === drawerBackdrop) closeLayoutDrawer();
  });
}
$("room-category-filter").addEventListener("change", renderBoard);
$("room-search").addEventListener("input", renderBoard);

$("category-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const values = formValues(e.target);
  const branchId = $("layout-branch").value;
  if (!branchId) {
    showMessage("Select a branch first.", "error");
    return;
  }
  const payload = { name: values.name };
  if (values.description) payload.description = values.description;
  try {
    const res = await applyChange("POST", "/branches/" + branchId + "/room-categories", payload);
    if (!res || res.cancelled) return;
    e.target.reset();
    if (res.status !== 202) showMessage("Category added.", "ok");
    await loadRooms();
  } catch (err) {
    showMessage(err.message, "error");
  }
});

$("floor-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const values = formValues(e.target);
  const payload = {
    branch_id: Number($("layout-branch").value),
    floor_number: Number(values.floor_number),
  };
  if (values.name) payload.name = values.name;
  try {
    const res = await applyChange("POST", "/floors", payload);
    if (!res || res.cancelled) return;
    e.target.reset();
    if (res.status !== 202) showMessage("Floor added.", "ok");
    await loadRooms();
  } catch (err) {
    showMessage(err.message, "error");
  }
});

$("room-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const values = formValues(e.target);
  if (!values.floor_id) {
    showMessage("Add a floor first.", "error");
    return;
  }
  if (!values.room_type) {
    showMessage("Add a room category first, then choose it here.", "error");
    return;
  }
  const count = values.similar_count === "" ? 1 : Number(values.similar_count);
  if (!Number.isInteger(count) || count < 1) {
    showMessage("Similar rooms must be a whole number, 1 or more.", "error");
    return;
  }
  const payload = {
    floor_id: Number(values.floor_id),
    room_number: values.room_number,
    room_type: values.room_type,
    facilities: splitTags(values.facilities || ""),
    packages: splitTags(values.packages || ""),
    count,
  };
  if (values.notes) payload.notes = values.notes;
  try {
    const res = await applyChange("POST", "/rooms/bulk", payload);
    if (!res || res.cancelled) return;
    e.target.reset();
    if (res.status !== 202) {
      const data = res.data;
      const numbers = data.map((room) => room.room_number).join(", ");
      showMessage(
        data.length + (data.length === 1 ? " room added: " : " similar rooms added: ") + numbers + ".",
        "ok"
      );
    }
    await loadRooms();
  } catch (err) {
    showMessage(err.message, "error");
  }
});

function splitTags(value) {
  return value.split(",").map((item) => item.trim()).filter(Boolean);
}

async function editCategory(category) {
  const name = window.prompt("New category name (leave empty to keep):", category.name);
  if (name === null) return;
  const description = window.prompt(
    "New description (leave empty to keep):",
    category.description || ""
  );
  if (description === null) return;
  const payload = {};
  if (name.trim()) payload.name = name.trim();
  if (description.trim()) payload.description = description.trim();
  if (!Object.keys(payload).length) return;
  try {
    const res = await applyChange("PATCH", "/room-categories/" + category.id, payload);
    if (!res || res.cancelled) return;
    if (res.status !== 202) showMessage("Category saved.", "ok");
    await loadRooms();
  } catch (err) {
    showMessage(err.message, "error");
  }
}

async function deleteCategory(category) {
  if (!window.confirm("Delete room category " + category.name + "?")) return;
  try {
    const res = await applyChange("DELETE", "/room-categories/" + category.id);
    if (!res || res.cancelled) return;
    if (res.status !== 202) showMessage("Category deleted.", "ok");
    await loadRooms();
  } catch (err) {
    showMessage(err.message, "error");
  }
}

// ---------------------------------------------------------------------------
// Room detail page (#/room/<id>)
// ---------------------------------------------------------------------------

export async function showRoomDetail(roomId) {
  const container = $("room-detail");
  container.innerHTML = '<p class="empty">Loading room...</p>';
  try {
    const { data: room } = await api("GET", "/rooms/" + roomId);
    currentRoom = room;
    const { data: history } = await api("GET", "/rooms/" + roomId + "/history");
    let locks = { active: null, history: [] };
    try {
      const { data } = await api("GET", "/rooms/" + roomId + "/locks");
      locks = data;
    } catch {
      locks = { active: null, history: [] };
    }
    let todayInfo = null;
    try {
      const { data } = await api(
        "GET",
        "/availability?branch_id=" + room.branch_id +
          "&check_in_date=" + todayString(0) + "&check_out_date=" + todayString(1)
      );
      todayInfo = data.rooms.find((r) => r.id === room.id) || null;
    } catch {
      todayInfo = null;
    }
    renderRoomDetail(room, history.history, todayInfo, locks);
  } catch (err) {
    container.innerHTML = "";
    showMessage(err.message, "error");
  }
}

function canUnlock(activeLock) {
  if (!activeLock) return false;
  if (!hasAnyPermission("POST /rooms/{room_id}/unlock")) return false;
  if (isCeo()) return true;
  return (
    activeLock.locked_by_type === "employee" &&
    store.user &&
    activeLock.locked_by_id === store.user.id
  );
}

function renderRoomDetail(room, history, todayInfo, locks) {
  const container = $("room-detail");
  container.innerHTML = "";
  const activeLock = (locks && locks.active) || null;
  const lockHistory = (locks && locks.history) || [];

  const card = el("div", "card");
  const hero = el("div", "room-hero");
  const left = el("div");
  left.append(el("div", "room-big-number", "Room " + room.room_number));
  const sub = el("div", "hint");
  const floorParts = formatFloorParts({
    floor_number: room.floor_number,
    name: room.floor_name,
  });
  sub.append(
    document.createTextNode(room.room_type + " · " + floorParts.inline)
  );
  left.append(sub);
  const statusWrap = el("div", "actions");
  if (activeLock) {
    statusWrap.append(el("span", "badge locked", "Locked by " + lockOwner(activeLock)));
  } else if (todayInfo) {
    const badge = el("span", "badge " + (todayInfo.available ? "accepted" : "declined"), todayInfo.available ? "Available today" : "Occupied today");
    statusWrap.append(badge);
    if (!todayInfo.available && todayInfo.booked_by.length) {
      statusWrap.append(el("span", "hint", "Guest: " + todayInfo.booked_by.map((b) => b.customer_name).join(", ")));
    }
  }
  const canLock = hasAnyPermission("POST /rooms/{room_id}/lock");
  const canOverride = isCeo() && activeLock && activeLock.locked_by_type !== "ceo";
  if (canLock && (!activeLock || canOverride)) {
    statusWrap.append(
      actionButton(canOverride ? "Lock room as CEO" : "Lock room", "", () => lockRoom(room))
    );
  }
  if (canUnlock(activeLock)) {
    statusWrap.append(actionButton("Unlock room", "danger", () => unlockRoom(room)));
  }
  if (canEditLayout()) {
    statusWrap.append(
      actionButton("Edit room", "", () => editRoom(room)),
      actionButton("Delete room", "danger", () => deleteRoom(room))
    );
  }
  hero.append(left, statusWrap);
  card.append(hero);

  const info = el("div", "info-grid");
  info.append(
    infoItem("Branch", room.branch_location || "-"),
    infoItem("Category", room.room_type),
    infoItem("Floor", floorParts.inline)
  );
  card.append(info);

  card.append(el("h3", "", "Facilities"));
  const facilities = el("div");
  if (room.facilities.length) {
    for (const item of room.facilities) facilities.append(el("span", "tag", item));
  } else {
    facilities.append(el("span", "hint", "No facilities listed."));
  }
  card.append(facilities);

  card.append(el("h3", "", "Packages"));
  const packages = el("div");
  if (room.packages.length) {
    for (const item of room.packages) packages.append(el("span", "tag", item));
  } else {
    packages.append(el("span", "hint", "No packages listed."));
  }
  card.append(packages);

  card.append(el("h3", "", "Notes"));
  card.append(el("p", room.notes ? "" : "hint", room.notes || "No notes."));

  card.append(el("h3", "", "Room lock"));
  if (activeLock) {
    const lockInfo = el("div");
    lockInfo.append(
      el(
        "p",
        "",
        "Locked by " + lockOwner(activeLock) +
          (activeLock.locked_by_type === "ceo" ? " (CEO)" : " (employee)") +
          " on " + formatWhen(activeLock.locked_at) +
          (activeLock.reason ? ". Reason: " + activeLock.reason : ".")
      )
    );
    if (activeLock.locked_by_type === "ceo") {
      lockInfo.append(el("p", "hint", "Only a CEO can unlock this room."));
    }
    card.append(lockInfo);
  } else {
    card.append(el("p", "hint", "This room is not locked."));
  }
  if (lockHistory.length) {
    const table = el("table");
    table.innerHTML =
      "<thead><tr><th>Locked by</th><th>Locked at</th><th>Reason</th><th>Released</th><th>Released by</th></tr></thead>";
    const tbody = el("tbody");
    for (const item of lockHistory) {
      const tr = el("tr");
      tr.append(
        el("td", "", lockOwner(item) + (item.locked_by_type === "ceo" ? " (CEO)" : "")),
        el("td", "", formatWhen(item.locked_at)),
        el("td", "", item.reason || "-"),
        el("td", "", item.released_at ? formatWhen(item.released_at) : "Still locked"),
        el("td", "", item.released_at ? (item.released_by_type === "ceo" ? "CEO" : "Employee") + (item.release_note ? " - " + item.release_note : "") : "-")
      );
      tbody.append(tr);
    }
    table.append(tbody);
    card.append(table);
  }
  container.append(card);

  const historyCard = el("div", "card");
  const head = el("div", "floor-head");
  head.append(el("h2", "", "Guest history"));
  const searchWrap = el("div", "actions");
  const search = el("input");
  search.placeholder = "Search guest name, phone or feedback";
  search.id = "room-history-search";
  search.style.minWidth = "240px";
  search.addEventListener("input", () => {
    clearTimeout(historySearchTimer);
    historySearchTimer = setTimeout(() => reloadHistory(room.id, search.value), 250);
  });
  searchWrap.append(search);
  head.append(searchWrap);
  historyCard.append(head);
  const historyList = el("div");
  historyList.id = "room-history-list";
  renderHistoryTable(historyList, history);
  historyCard.append(historyList);
  container.append(historyCard);
}

function infoItem(label, value) {
  const item = el("div", "info-item");
  item.append(el("div", "info-label", label), el("div", "info-value", value));
  return item;
}

async function reloadHistory(roomId, term) {
  const list = $("room-history-list");
  if (!list) return;
  try {
    const q = term.trim() ? "?q=" + encodeURIComponent(term.trim()) : "";
    const { data } = await api("GET", "/rooms/" + roomId + "/history" + q);
    renderHistoryTable(list, data.history);
  } catch (err) {
    showMessage(err.message, "error");
  }
}

function renderHistoryTable(container, history) {
  container.innerHTML = "";
  if (!history.length) {
    container.innerHTML = '<p class="empty">No stays found for this room.</p>';
    return;
  }
  const table = el("table");
  table.innerHTML =
    "<thead><tr><th>Guest</th><th>Phone</th><th>Check in</th><th>Check out</th><th>Status</th><th>Feedback</th><th>Notes</th></tr></thead>";
  const tbody = el("tbody");
  for (const h of history) {
    const tr = el("tr");
    for (const value of [
      h.customer_name,
      h.customer_phone,
      h.check_in_date,
      h.check_out_date,
      statusLabel(h.status),
      h.customer_review,
      h.notes || "-",
    ]) {
      tr.append(el("td", "", value == null ? "-" : String(value)));
    }
    tbody.append(tr);
  }
  table.append(tbody);
  container.append(table);
}

async function lockRoom(room) {
  const reason = window.prompt("Reason for locking room " + room.room_number + " (optional):", "");
  if (reason === null) return;
  try {
    clearMessage();
    const payload = reason.trim() ? { reason: reason.trim() } : {};
    await api("POST", "/rooms/" + room.id + "/lock", payload);
    showMessage("Room " + room.room_number + " locked.", "ok");
    await showRoomDetail(room.id);
  } catch (err) {
    showMessage(err.message, "error");
  }
}

async function unlockRoom(room) {
  if (!window.confirm("Unlock room " + room.room_number + "?")) return;
  try {
    clearMessage();
    await api("POST", "/rooms/" + room.id + "/unlock", {});
    showMessage("Room " + room.room_number + " unlocked.", "ok");
    await showRoomDetail(room.id);
  } catch (err) {
    showMessage(err.message, "error");
  }
}

async function editRoom(room) {
  const number = window.prompt("Room number (leave empty to keep):", room.room_number);
  if (number === null) return;
  const type = window.prompt(
    "Category (leave empty to keep). Current categories: " +
      (boardCategories.map((c) => c.name).join(", ") || "none") +
      ":",
    room.room_type
  );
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
  try {
    const res = await applyChange("PATCH", "/rooms/" + room.id, payload);
    if (!res || res.cancelled) return;
    if (res.status !== 202) showMessage("Room saved.", "ok");
    await showRoomDetail(room.id);
  } catch (err) {
    showMessage(err.message, "error");
  }
}

async function deleteRoom(room) {
  if (!window.confirm("Delete room " + room.room_number + "?")) return;
  try {
    const res = await applyChange("DELETE", "/rooms/" + room.id);
    if (!res || res.cancelled) return;
    if (res.status !== 202) showMessage("Room deleted.", "ok");
    location.hash = "#/rooms";
  } catch (err) {
    showMessage(err.message, "error");
  }
}

export { currentRoom };
