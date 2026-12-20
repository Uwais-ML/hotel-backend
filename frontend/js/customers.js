import { $, actionButton, addOptionalNumber, cell, clearMessage, dropEmpty, formValues, showMessage, submitChange, api } from "./core.js";

export async function loadCustomers() {
  const container = $("customers-list");
  try {
    const { data } = await api("GET", "/customers");
    container.innerHTML = "";
    if (!data.length) {
      container.innerHTML = '<p class="empty">No customers yet.</p>';
      return;
    }
    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th>ID</th><th>Name</th><th>Booking ID</th><th>Aadhaar</th><th>Phone</th><th>Branch</th><th>Review</th><th>Actions</th></tr></thead>";
    const tbody = document.createElement("tbody");
    for (const c of data) {
      const tr = document.createElement("tr");
      tr.append(
        cell(c.id),
        cell(c.name),
        cell(c.booking_id),
        cell(c.aadhaar_number),
        cell(c.phone_number),
        cell(c.branch_id),
        cell(c.review)
      );
      const td = document.createElement("td");
      td.className = "actions";
      td.append(
        actionButton("Review", "", () => reviewCustomer(c)),
        actionButton("Edit", "", () => editCustomer(c)),
        actionButton("Delete", "danger", () => deleteCustomer(c))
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

$("customer-create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const payload = formValues(e.target);
  addOptionalNumber(payload, "branch_id");
  dropEmpty(payload);
  await submitChange("POST", "/customers", payload, e.target);
});

async function reviewCustomer(customer) {
  const current = customer.review === "neutral" ? "" : customer.review;
  const review = window.prompt(
    "Feedback for " + customer.name + " (given after checkout):",
    current
  );
  if (review === null) return;
  if (!review.trim()) {
    showMessage("Feedback cannot be empty.", "error");
    return;
  }
  try {
    clearMessage();
    await api("PATCH", "/customers/" + customer.id + "/review", {
      review: review.trim(),
    });
    showMessage("Feedback saved for " + customer.name + ".", "ok");
    await refreshAll();
  } catch (err) {
    showMessage(err.message, "error");
  }
}

async function editCustomer(c) {
  const name = window.prompt("New name (leave empty to keep):", "");
  if (name === null) return;
  const booking = window.prompt("New booking ID (leave empty to keep):", "");
  if (booking === null) return;
  const aadhaar = window.prompt("New Aadhaar number (leave empty to keep):", "");
  if (aadhaar === null) return;
  const phone = window.prompt("New phone number (leave empty to keep):", "");
  if (phone === null) return;
  const email = window.prompt("New email (leave empty to keep):", "");
  if (email === null) return;

  const payload = {};
  if (name.trim()) payload.name = name.trim();
  if (booking.trim()) payload.booking_id = booking.trim();
  if (aadhaar.trim()) payload.aadhaar_number = aadhaar.trim();
  if (phone.trim()) payload.phone_number = phone.trim();
  if (email.trim()) payload.email = email.trim();
  if (!Object.keys(payload).length) return;
  await submitChange("PATCH", "/customers/" + c.id, payload, null);
}

async function deleteCustomer(c) {
  if (!window.confirm("Delete customer " + c.id + " (" + c.name + ") and all their stays?")) return;
  await submitChange("DELETE", "/customers/" + c.id, undefined, null);
}
