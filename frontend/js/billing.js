// GST Billing, Invoices, and Payment Links page.

import { $, actionButton, api, cell, clearMessage, formatWhen, isCeo, showMessage } from "./core.js";
import { openDrawer } from "./ui.js";

function renderPrintableInvoice(inv, settings) {
  const wrap = document.createElement("div");
  wrap.className = "invoice-sheet";
  wrap.innerHTML = `
    <div class="invoice-head">
      <div>
        <strong>${settings.legal_name || "Hotel"}</strong>
        <div class="hint">${settings.gstin ? "GSTIN: " + settings.gstin : "GSTIN not set"} &middot; State ${settings.state_code || "27"}</div>
      </div>
      <div class="invoice-num">
        <div><strong>${inv.invoice_number}</strong></div>
        <div class="hint">SAC ${inv.sac_code || "996311"}</div>
      </div>
    </div>
    <div class="invoice-rows">
      <div><span>Guest</span><span>${inv.customer_name}</span></div>
      <div><span>Phone</span><span>${inv.customer_phone || "-"}</span></div>
      <div><span>Room Charges</span><span>INR ${Number(inv.subtotal).toFixed(2)}</span></div>
      ${inv.cgst_amount ? `<div><span>CGST</span><span>INR ${Number(inv.cgst_amount).toFixed(2)}</span></div>` : ""}
      ${inv.sgst_amount ? `<div><span>SGST</span><span>INR ${Number(inv.sgst_amount).toFixed(2)}</span></div>` : ""}
      ${inv.igst_amount ? `<div><span>IGST</span><span>INR ${Number(inv.igst_amount).toFixed(2)}</span></div>` : ""}
      <div class="invoice-total"><span>Total</span><span>INR ${Number(inv.total_amount).toFixed(2)}</span></div>
      <div><span>Status</span><span>${inv.payment_status === "paid" ? "Paid" : "Unpaid"}</span></div>
    </div>
  `;
  const printBtn = document.createElement("button");
  printBtn.type = "button";
  printBtn.className = "primary";
  printBtn.textContent = "Print / Save PDF";
  printBtn.addEventListener("click", () => window.print());
  wrap.append(printBtn);
  openDrawer({ title: "GST Invoice " + inv.invoice_number, bodyNode: wrap });
}

let cachedSettings = {};

export async function loadBilling() {
  try {
    const [settingsRes, invRes, linkRes, bookingsRes] = await Promise.all([
      api("GET", "/billing/settings"),
      api("GET", "/billing/invoices"),
      api("GET", "/payment-links"),
      api("GET", "/bookings").catch(() => ({ data: [] })),
    ]);

    cachedSettings = settingsRes.data || {};
    const form = $("billing-settings-form");
    if (form) {
      form.elements.legal_name.value = cachedSettings.legal_name || "";
      form.elements.gstin.value = cachedSettings.gstin || "";
      form.elements.state_code.value = cachedSettings.state_code || "27";
      form.elements.invoice_prefix.value = cachedSettings.invoice_prefix || "INV-";
      form.elements.gst_rate.value = cachedSettings.gst_rate != null ? cachedSettings.gst_rate : 12;
      form.classList.toggle("hidden", !isCeo());
    }

    const bookingSelect = $("billing-booking-select");
    if (bookingSelect) {
      bookingSelect.innerHTML = "";
      const list = bookingsRes.data || [];
      if (!list.length) {
        bookingSelect.innerHTML = '<option value="">No bookings available</option>';
      } else {
        for (const b of list) {
          const opt = document.createElement("option");
          opt.value = b.id;
          opt.textContent = `${b.code || "Booking #" + b.id} · ${b.primary_guest_name || "Guest"} (${b.check_in_date})`;
          bookingSelect.append(opt);
        }
      }
    }

    const invContainer = $("invoices-list");
    const invs = invRes.data || [];
    invContainer.innerHTML = "";
    if (!invs.length) {
      invContainer.innerHTML = '<p class="empty">No GST invoices issued yet.</p>';
    } else {
      const table = document.createElement("table");
      table.innerHTML = "<thead><tr><th>Invoice</th><th>Guest</th><th>Subtotal</th><th>GST</th><th>Total</th><th>Status</th><th>Issued</th><th>Actions</th></tr></thead>";
      const tbody = document.createElement("tbody");
      for (const inv of invs) {
        const tr = document.createElement("tr");
        const tax = Number(inv.cgst_amount || 0) + Number(inv.sgst_amount || 0) + Number(inv.igst_amount || 0);
        const statusTd = document.createElement("td");
        const badge = document.createElement("span");
        badge.className = "badge " + (inv.payment_status === "paid" ? "accepted" : "pending");
        badge.textContent = inv.payment_status === "paid" ? "Paid" : "Unpaid";
        statusTd.append(badge);
        const actTd = document.createElement("td");
        actTd.className = "actions";
        actTd.append(actionButton("View / Print", "", () => renderPrintableInvoice(inv, cachedSettings)));
        tr.append(
          cell(inv.invoice_number),
          cell(inv.customer_name),
          cell("INR " + Number(inv.subtotal).toFixed(2)),
          cell("INR " + tax.toFixed(2)),
          cell("INR " + Number(inv.total_amount).toFixed(2)),
          statusTd,
          cell(formatWhen(inv.issued_at)),
          actTd
        );
        tbody.append(tr);
      }
      table.append(tbody);
      invContainer.append(table);
    }

    const linkContainer = $("payment-links-list");
    const links = linkRes.data || [];
    linkContainer.innerHTML = "";
    if (!links.length) {
      linkContainer.innerHTML = '<p class="empty">No payment links created yet.</p>';
    } else {
      const table = document.createElement("table");
      table.innerHTML = "<thead><tr><th>Guest</th><th>Phone</th><th>Amount</th><th>Status</th><th>Created</th><th>Checkout Link</th></tr></thead>";
      const tbody = document.createElement("tbody");
      for (const pl of links) {
        const tr = document.createElement("tr");
        const statusTd = document.createElement("td");
        const badge = document.createElement("span");
        badge.className = "badge " + (pl.status === "paid" ? "accepted" : "pending");
        badge.textContent = pl.status === "paid" ? "Paid" : "Awaiting payment";
        statusTd.append(badge);

        const linkTd = document.createElement("td");
        linkTd.className = "actions";
        const url = location.origin + "/pay/" + pl.token;
        const openLink = document.createElement("a");
        openLink.href = url;
        openLink.target = "_blank";
        openLink.rel = "noopener";
        openLink.className = "btn-link";
        openLink.textContent = "Open";
        linkTd.append(
          openLink,
          actionButton("Copy link", "", async () => {
            try {
              await navigator.clipboard.writeText(url);
              showMessage("Payment link copied.", "ok");
            } catch {
              showMessage(url, "info");
            }
          })
        );
        tr.append(
          cell(pl.customer_name),
          cell(pl.customer_phone),
          cell("INR " + Number(pl.amount).toFixed(2)),
          statusTd,
          cell(formatWhen(pl.created_at)),
          linkTd
        );
        tbody.append(tr);
      }
      table.append(tbody);
      linkContainer.append(table);
    }
  } catch (err) {
    showMessage(err.message, "error");
  }
}

$("billing-settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    clearMessage();
    await api("POST", "/billing/settings", {
      legal_name: f.elements.legal_name.value.trim(),
      gstin: f.elements.gstin.value.trim() || null,
      state_code: f.elements.state_code.value.trim() || "27",
      invoice_prefix: f.elements.invoice_prefix.value.trim() || "INV-",
      gst_rate: Number(f.elements.gst_rate.value || 12),
    });
    showMessage("GST billing settings saved.", "ok");
    await loadBilling();
  } catch (err) {
    showMessage(err.message, "error");
  }
});

$("billing-create-invoice-btn").addEventListener("click", async () => {
  const bookingId = Number($("billing-booking-select").value);
  if (!bookingId) {
    showMessage("Select a booking first.", "error");
    return;
  }
  try {
    clearMessage();
    const interstate = $("billing-interstate").checked;
    const { data } = await api("POST", "/billing/invoices", { booking_id: bookingId, interstate });
    showMessage("GST Invoice " + data.invoice_number + " issued.", "ok");
    await loadBilling();
  } catch (err) {
    showMessage(err.message, "error");
  }
});

$("billing-create-link-btn").addEventListener("click", async () => {
  const bookingId = Number($("billing-booking-select").value);
  if (!bookingId) {
    showMessage("Select a booking first.", "error");
    return;
  }
  try {
    clearMessage();
    const { data } = await api("POST", "/payment-links", { booking_id: bookingId });
    showMessage("Payment link created for INR " + Number(data.amount).toFixed(2) + ".", "ok");
    await loadBilling();
  } catch (err) {
    showMessage(err.message, "error");
  }
});
