// Meta Embedded Signup + WhatsApp Business CRM, Standardized Templates, and Verification Tracking.

import { $, actionButton, api, cell, clearMessage, formatWhen, isCeo, showMessage } from "./core.js";

const VERIFICATION_LABELS = {
  none: "General chat",
  in_progress: "Document verification in progress",
  verified: "Document verified",
  rejected: "Document rejected",
};

let metaConfig = {};
let embeddedSession = { waba_id: null, phone_number_id: null };

if (typeof window !== "undefined") {
  window.addEventListener("message", (event) => {
    if (!event.origin || !event.origin.endsWith("facebook.com")) return;
    try {
      const payload = typeof event.data === "string" ? JSON.parse(event.data) : event.data;
      if (payload && payload.type === "WA_EMBEDDED_SIGNUP" && payload.event === "FINISH" && payload.data) {
        embeddedSession = {
          waba_id: payload.data.waba_id || null,
          phone_number_id: payload.data.phone_number_id || null,
        };
      }
    } catch {
      // Ignore non-JSON postMessage events from other scripts.
    }
  });
}

function loadMetaSdk(appId) {
  return new Promise((resolve) => {
    if (!appId) return resolve(false);
    if (window.FB) return resolve(true);
    window.fbAsyncInit = function () {
      window.FB.init({ appId, autoLogAppEvents: true, xfbml: true, version: "v21.0" });
      resolve(true);
    };
    const s = document.createElement("script");
    s.src = "https://connect.facebook.net/en_US/sdk.js";
    s.async = true;
    s.defer = true;
    s.onerror = () => resolve(false);
    document.head.append(s);
  });
}

export async function loadWhatsApp() {
  try {
    const [cfgRes, tplRes, msgRes] = await Promise.all([
      api("GET", "/whatsapp/config"),
      api("GET", "/whatsapp/templates"),
      api("GET", "/whatsapp/messages"),
    ]);

    metaConfig = cfgRes.data || {};
    if (metaConfig.meta_app_id) {
      loadMetaSdk(metaConfig.meta_app_id);
    }
    const statusEl = $("wa-connection-status");
    const webhookEl = $("wa-webhook-url");
    const verifyEl = $("wa-verify-token");
    const conn = metaConfig.connection;

    if (statusEl) {
      statusEl.innerHTML = "";
      const badge = document.createElement("span");
      badge.className = "badge " + (metaConfig.connected ? "accepted" : "pending");
      badge.textContent = metaConfig.connected
        ? `Connected (${conn.display_phone || conn.phone_number_id})`
        : "Not connected yet";
      statusEl.append(badge);
    }
    if (webhookEl) webhookEl.textContent = metaConfig.webhook_url || "-";
    if (verifyEl) verifyEl.textContent = conn ? conn.verify_token : "Generated after connecting";

    const tplSelect = $("wa-send-template");
    const tplContainer = $("wa-templates-list");
    const templates = tplRes.data || [];
    if (tplSelect) {
      tplSelect.innerHTML = '<option value="">Custom message</option>';
      for (const t of templates) {
        if (t.status === "approved") {
          const opt = document.createElement("option");
          opt.value = t.name;
          opt.textContent = t.name.replace(/_/g, " ");
          tplSelect.append(opt);
        }
      }
    }

    tplContainer.innerHTML = "";
    if (!templates.length) {
      tplContainer.innerHTML = '<p class="empty">No standardized templates yet.</p>';
    } else {
      const table = document.createElement("table");
      table.innerHTML = "<thead><tr><th>Template</th><th>Message</th><th>Status</th>" + (isCeo() ? "<th>Actions</th>" : "") + "</tr></thead>";
      const tbody = document.createElement("tbody");
      for (const t of templates) {
        const tr = document.createElement("tr");
        const statusTd = document.createElement("td");
        const badge = document.createElement("span");
        badge.className = "badge " + (t.status === "approved" ? "accepted" : "pending");
        badge.textContent = t.status === "approved" ? "Approved" : "Pending CEO approval";
        statusTd.append(badge);
        tr.append(cell(t.name.replace(/_/g, " ")), cell(t.body), statusTd);
        if (isCeo()) {
          const td = document.createElement("td");
          td.className = "actions";
          if (t.status !== "approved") {
            td.append(
              actionButton("Approve", "", async () => {
                badge.className = "badge accepted";
                badge.textContent = "Approved";
                td.innerHTML = "";
                try {
                  await api("POST", "/whatsapp/templates/" + t.id + "/approve");
                  showMessage("Template approved.", "ok");
                } catch (err) {
                  showMessage(err.message, "error");
                  await loadWhatsApp();
                }
              })
            );
          }
          tr.append(td);
        }
        tbody.append(tr);
      }
      table.append(tbody);
      tplContainer.append(table);
    }

    const msgContainer = $("wa-messages-list");
    const messages = msgRes.data || [];
    msgContainer.innerHTML = "";
    if (!messages.length) {
      msgContainer.innerHTML = '<p class="empty">No WhatsApp guest messages yet.</p>';
    } else {
      const table = document.createElement("table");
      table.innerHTML = "<thead><tr><th>When</th><th>Guest</th><th>Direction</th><th>Message</th><th>Verification</th><th>Actions</th></tr></thead>";
      const tbody = document.createElement("tbody");
      for (const m of messages) {
        const tr = document.createElement("tr");
        const verTd = document.createElement("td");
        const vBadge = document.createElement("span");
        const vs = m.verification_status || "none";
        vBadge.className = "badge " + (vs === "verified" ? "accepted" : vs === "in_progress" ? "pending" : vs === "rejected" ? "declined" : "");
        vBadge.textContent = VERIFICATION_LABELS[vs] || vs;
        verTd.append(vBadge);

        const actTd = document.createElement("td");
        actTd.className = "actions";
        actTd.append(
          actionButton("In progress", "", () => setDocStatus(m, "in_progress", vBadge)),
          actionButton("Verify ID", "", () => setDocStatus(m, "verified", vBadge))
        );

        tr.append(
          cell(formatWhen(m.created_at)),
          cell((m.customer_name || "Guest") + " (" + m.customer_phone + ")"),
          cell(m.direction === "inbound" ? "From guest" : "Sent"),
          cell(m.message_text),
          verTd,
          actTd
        );
        tbody.append(tr);
      }
      table.append(tbody);
      msgContainer.append(table);
    }
  } catch (err) {
    showMessage(err.message, "error");
  }
}

async function setDocStatus(msg, status, badge) {
  if (badge) {
    badge.className = "badge " + (status === "verified" ? "accepted" : "pending");
    badge.textContent = VERIFICATION_LABELS[status] || status;
  }
  try {
    await api("POST", "/whatsapp/messages/" + msg.id + "/verify", { verification_status: status });
    showMessage("Updated: " + (VERIFICATION_LABELS[status] || status) + ".", "ok");
  } catch (err) {
    showMessage(err.message, "error");
    await loadWhatsApp();
  }
}

$("wa-embedded-signup-btn").addEventListener("click", () => {
  if (!isCeo()) {
    showMessage("Only a CEO can connect WhatsApp Business.", "error");
    return;
  }
  const appId = metaConfig.meta_app_id;
  const configId = metaConfig.meta_config_id;
  if (appId && configId && window.FB) {
    try {
      window.FB.login(
        (response) => {
          if (response && response.authResponse && response.authResponse.code) {
            api("POST", "/whatsapp/embedded-signup", {
              code: response.authResponse.code,
              waba_id: embeddedSession.waba_id,
              phone_number_id: embeddedSession.phone_number_id,
            })
              .then(() => {
                showMessage("Meta WhatsApp Business connected.", "ok");
                return loadWhatsApp();
              })
              .catch((err) => showMessage(err.message, "error"));
          } else {
            showMessage("Meta signup was cancelled or popup was closed.", "info");
          }
        },
        {
          config_id: configId,
          response_type: "code",
          override_default_response_type: true,
          extras: { setup: {}, featureType: "", sessionInfoVersion: "3" },
        }
      );
      return;
    } catch (err) {
      showMessage("Facebook Login error: " + err.message, "error");
    }
  }
  $("wa-manual-connect-form").classList.remove("hidden");
  showMessage(
    appId && configId
      ? "Facebook Login SDK was blocked or is still loading. Allow connect.facebook.net or connect using your WABA & Phone Number ID below."
      : "Enter your Meta Business WABA & Phone Number ID below to complete connection.",
    "info"
  );
});

$("wa-manual-connect-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    clearMessage();
    await api("POST", "/whatsapp/embedded-signup", {
      waba_id: f.elements.waba_id.value.trim(),
      phone_number_id: f.elements.phone_number_id.value.trim(),
      display_phone: f.elements.display_phone.value.trim() || null,
      access_token: f.elements.access_token.value.trim() || null,
    });
    showMessage("Meta WhatsApp Business connected & standardized templates enabled.", "ok");
    await loadWhatsApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
});

$("wa-template-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    clearMessage();
    await api("POST", "/whatsapp/templates", {
      name: f.elements.name.value.trim(),
      category: f.elements.category.value,
      body: f.elements.body.value.trim(),
    });
    f.reset();
    showMessage("Standardized reply template saved.", "ok");
    await loadWhatsApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
});

$("wa-send-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    clearMessage();
    await api("POST", "/whatsapp/send", {
      customer_phone: f.elements.customer_phone.value.trim(),
      customer_name: f.elements.customer_name.value.trim() || null,
      template_name: f.elements.template_name.value || null,
      message_text: f.elements.message_text.value.trim() || null,
    });
    f.elements.message_text.value = "";
    showMessage("WhatsApp message logged & dispatched.", "ok");
    await loadWhatsApp();
  } catch (err) {
    showMessage(err.message, "error");
  }
});
