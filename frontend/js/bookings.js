import { actionButton, applyChange, cell, showMessage, statusBadge, refreshApp, $, api } from "./core.js";

export async function loadBookings() {
  const container = $("bookings-list");
  try {
    const { data } = await api("GET", "/bookings");
    container.innerHTML = "";
    if (!data.length) {
      container.innerHTML = '<p class="empty">No bookings yet.</p>';
      return;
    }
    const table = document.createElement("table");
    table.innerHTML =
      "<thead><tr><th>Code</th><th>Branch</th><th>Check in</th><th>Check out</th><th>Rooms</th><th>Guests</th><th>Status</th><th>Actions</th></tr></thead>";
    const tbody = document.createElement("tbody");
    for (const b of data) {
      const tr = document.createElement("tr");
      tr.append(
        cell(b.code),
        cell(b.branch_location || b.branch_id),
        cell(b.check_in_date),
        cell(b.check_out_date),
        cell(b.rooms.map((r) => r.room_number + " (" + r.floor_name + ")").join(", ")),
        cell(b.guests.map((g) => g.name).join(", "))
      );
      const statusTd = document.createElement("td");
      statusTd.append(statusBadge(b.status));
      tr.append(statusTd);
      const td = document.createElement("td");
      td.className = "actions";
      td.append(actionButton("Delete", "danger", () => deleteBooking(b)));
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

async function deleteBooking(booking) {
  if (!window.confirm("Delete booking " + booking.code + "? Its room stays are removed too. Guest records stay in Customers.")) return;
  try {
    const res = await applyChange("DELETE", "/bookings/" + booking.id);
    if (!res || res.cancelled) return;
    if (res.status !== 202) showMessage("Booking deleted.", "ok");
    await refreshApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
}
