// Feature-grouped permission picker: maps API endpoints to plain-language hotel features.

import { api, el, isCeo, store } from "./core.js";

let optionsCache = null;
let cacheKey = null;

const FEATURE_GROUPS = [
  {
    id: "bookings",
    title: "Bookings & Availability",
    items: {
      "GET /availability": "Check room availability",
      "GET /bookings": "View bookings list",
      "GET /bookings/{booking_id}": "View booking details",
      "POST /bookings": "Create bookings",
      "POST /bookings/extract-aadhaar": "Scan Aadhaar IDs (OCR)",
      "DELETE /bookings/{booking_id}": "Cancel / delete bookings",
    },
  },
  {
    id: "stays",
    title: "Stays & Front Desk",
    items: {
      "GET /stays": "View stays list",
      "GET /stays/{stay_id}": "View stay details",
      "POST /stays": "Create stays",
      "PATCH /stays/{stay_id}": "Edit stays",
      "POST /stays/{stay_id}/check-in": "Check guests in",
      "POST /stays/{stay_id}/check-out": "Check guests out",
      "DELETE /stays/{stay_id}": "Delete stays",
    },
  },
  {
    id: "customers",
    title: "Customers & Guests",
    items: {
      "GET /customers": "View customers list",
      "GET /customers/{customer_id}": "View customer details",
      "POST /customers": "Add customers",
      "PATCH /customers/{customer_id}": "Edit customers",
      "PATCH /customers/{customer_id}/review": "Review / verify customer IDs",
      "DELETE /customers/{customer_id}": "Delete customers",
    },
  },
  {
    id: "rooms",
    title: "Rooms & Floor Layout",
    items: {
      "GET /rooms": "View rooms",
      "GET /rooms/{room_id}": "View room details",
      "GET /rooms/{room_id}/history": "View room history",
      "GET /rooms/{room_id}/locks": "View room locks",
      "POST /rooms": "Add a room",
      "POST /rooms/bulk": "Add rooms in bulk",
      "PATCH /rooms/{room_id}": "Edit room status or details",
      "POST /rooms/{room_id}/lock": "Lock rooms",
      "POST /rooms/{room_id}/unlock": "Unlock rooms",
      "DELETE /rooms/{room_id}": "Delete rooms",
      "GET /floors": "View floors",
      "POST /floors": "Add floors",
      "PATCH /floors/{floor_id}": "Edit floors",
      "DELETE /floors/{floor_id}": "Delete floors",
      "GET /branches/{branch_id}/room-categories": "View room categories",
      "POST /branches/{branch_id}/room-categories": "Add room categories",
      "PATCH /room-categories/{category_id}": "Edit room categories",
      "DELETE /room-categories/{category_id}": "Delete room categories",
    },
  },
  {
    id: "branches",
    title: "Branches",
    items: {
      "GET /branches": "View branches",
      "GET /branches/{branch_id}": "View branch details",
      "GET /branches/{branch_id}/layout": "View branch floor layout",
      "POST /branches": "Create branches",
      "PATCH /branches/{branch_id}": "Edit branches",
      "DELETE /branches/{branch_id}": "Delete branches",
    },
  },
  {
    id: "resources",
    title: "Resources & Supplies",
    items: {
      "GET /resources": "View resources & supplies",
      "GET /resources/{resource_id}": "View resource details",
      "POST /resources": "Add resources",
      "PATCH /resources/{resource_id}": "Update resource stock",
      "POST /resources/{resource_id}/request": "Request resources",
      "DELETE /resources/{resource_id}": "Delete resources",
    },
  },
  {
    id: "tasks",
    title: "Tasks",
    items: {
      "GET /tasks": "View tasks",
      "GET /tasks/{task_id}": "View task details",
      "POST /tasks": "Assign / create tasks",
      "POST /tasks/{task_id}/submit": "Submit tasks for review",
      "POST /tasks/{task_id}/approve": "Approve tasks",
      "POST /tasks/{task_id}/reject": "Reject tasks",
      "POST /tasks/{task_id}/forward": "Forward tasks",
      "POST /tasks/{task_id}/timer": "Track task timer",
    },
  },
  {
    id: "tickets",
    title: "Tickets & Approvals",
    items: {
      "GET /tickets": "View approval tickets",
      "GET /tickets/{ticket_id}": "View ticket details",
      "POST /tickets": "Raise approval tickets",
      "POST /tickets/{ticket_id}/accept": "Accept tickets",
      "POST /tickets/{ticket_id}/decline": "Decline tickets",
    },
  },
  {
    id: "team",
    title: "Team & Management",
    items: {
      "GET /employees": "View staff list",
      "GET /employees/{employee_id}": "View staff details",
      "POST /employees": "Add staff",
      "PATCH /employees/{employee_id}": "Edit staff",
      "DELETE /employees/{employee_id}": "Delete staff",
      "GET /ceos": "View CEOs",
      "POST /ceos": "Add co-CEOs",
    },
  },
  {
    id: "notifications",
    title: "Notifications",
    items: {
      "GET /notifications": "View notifications",
      "POST /notifications/{notification_id}/read": "Mark notifications as read",
    },
  },
  {
    id: "billing",
    title: "Billing, GST & Payment Links",
    items: {
      "GET /billing/settings": "View GST billing settings",
      "POST /billing/settings": "Update GST billing settings",
      "GET /billing/invoices": "View GST invoices",
      "POST /billing/invoices": "Issue GST invoices",
      "GET /billing/bookings/{booking_id}/preview": "Inspect room price & GST breakdown",
      "GET /payment-links": "View payment links",
      "POST /payment-links": "Create Razorpay payment links",
      "GET /exports/csv": "Export branch data (CSV)",
    },
  },
  {
    id: "whatsapp",
    title: "WhatsApp CRM & Verification",
    items: {
      "GET /whatsapp/config": "View WhatsApp connection",
      "POST /whatsapp/embedded-signup": "Connect Meta Business account",
      "GET /whatsapp/templates": "View standardized reply templates",
      "POST /whatsapp/templates": "Create standardized reply templates",
      "POST /whatsapp/templates/{template_id}/approve": "Approve reply templates",
      "GET /whatsapp/messages": "View guest WhatsApp chats",
      "POST /whatsapp/send": "Send WhatsApp messages",
      "POST /whatsapp/messages/{message_id}/verify": "Update document verification status",
    },
  },
  {
    id: "ai",
    title: "AI Assistant & Knowledge Base",
    items: {
      "GET /ai/usage": "View AI token usage & quota",
      "POST /ai/chat": "Use AI Operations Assistant",
      "POST /ai/chat/stream": "Stream answers from the AI Operations Assistant",
      "POST /ai/documents": "Upload hotel knowledge documents",
    },
  },
];

const PRESETS = [
  {
    label: "Front Desk",
    endpoints: [
      "GET /availability",
      "GET /bookings",
      "GET /bookings/{booking_id}",
      "POST /bookings",
      "POST /bookings/extract-aadhaar",
      "GET /stays",
      "GET /stays/{stay_id}",
      "POST /stays",
      "PATCH /stays/{stay_id}",
      "POST /stays/{stay_id}/check-in",
      "POST /stays/{stay_id}/check-out",
      "GET /customers",
      "GET /customers/{customer_id}",
      "POST /customers",
      "PATCH /customers/{customer_id}",
      "GET /rooms",
      "GET /rooms/{room_id}",
      "GET /floors",
      "GET /branches/{branch_id}/room-categories",
      "GET /branches",
      "GET /branches/{branch_id}/layout",
      "GET /resources",
      "POST /resources/{resource_id}/request",
      "GET /notifications",
      "POST /notifications/{notification_id}/read",
    ],
  },
  {
    label: "Branch Manager",
    endpoints: [
      "GET /availability",
      "GET /bookings",
      "GET /bookings/{booking_id}",
      "POST /bookings",
      "POST /bookings/extract-aadhaar",
      "DELETE /bookings/{booking_id}",
      "GET /stays",
      "GET /stays/{stay_id}",
      "POST /stays",
      "PATCH /stays/{stay_id}",
      "POST /stays/{stay_id}/check-in",
      "POST /stays/{stay_id}/check-out",
      "GET /customers",
      "GET /customers/{customer_id}",
      "POST /customers",
      "PATCH /customers/{customer_id}",
      "PATCH /customers/{customer_id}/review",
      "GET /rooms",
      "GET /rooms/{room_id}",
      "GET /rooms/{room_id}/history",
      "GET /rooms/{room_id}/locks",
      "POST /rooms",
      "POST /rooms/bulk",
      "PATCH /rooms/{room_id}",
      "POST /rooms/{room_id}/lock",
      "POST /rooms/{room_id}/unlock",
      "GET /floors",
      "POST /floors",
      "PATCH /floors/{floor_id}",
      "GET /branches/{branch_id}/room-categories",
      "POST /branches/{branch_id}/room-categories",
      "PATCH /room-categories/{category_id}",
      "GET /branches",
      "GET /branches/{branch_id}",
      "GET /branches/{branch_id}/layout",
      "GET /resources",
      "GET /resources/{resource_id}",
      "POST /resources",
      "PATCH /resources/{resource_id}",
      "POST /resources/{resource_id}/request",
      "GET /tasks",
      "GET /tasks/{task_id}",
      "POST /tasks",
      "POST /tasks/{task_id}/submit",
      "POST /tasks/{task_id}/timer",
      "POST /tasks/{task_id}/approve",
      "POST /tasks/{task_id}/reject",
      "POST /tasks/{task_id}/forward",
      "GET /tickets",
      "GET /tickets/{ticket_id}",
      "POST /tickets",
      "GET /employees",
      "GET /employees/{employee_id}",
      "POST /employees",
      "PATCH /employees/{employee_id}",
      "GET /notifications",
      "POST /notifications/{notification_id}/read",
    ],
  },
  {
    label: "Housekeeping",
    endpoints: [
      "GET /rooms",
      "GET /rooms/{room_id}",
      "PATCH /rooms/{room_id}",
      "GET /floors",
      "GET /branches/{branch_id}/layout",
      "GET /resources",
      "POST /resources/{resource_id}/request",
      "GET /tasks",
      "GET /tasks/{task_id}",
      "POST /tasks/{task_id}/submit",
      "POST /tasks/{task_id}/timer",
      "GET /notifications",
      "POST /notifications/{notification_id}/read",
    ],
  },
];

// Selecting an action automatically enables its prerequisite / paired features.
const AUTO_PAIRS = {
  "POST /tasks": ["GET /tasks", "GET /tasks/{task_id}", "POST /tasks/{task_id}/approve", "POST /tasks/{task_id}/reject", "GET /notifications", "POST /notifications/{notification_id}/read"],
  "POST /tasks/{task_id}/forward": ["GET /tasks", "GET /tasks/{task_id}", "POST /tasks/{task_id}/approve", "POST /tasks/{task_id}/reject", "GET /notifications", "POST /notifications/{notification_id}/read"],
  "POST /tasks/{task_id}/submit": ["GET /tasks", "GET /tasks/{task_id}", "POST /tasks/{task_id}/timer", "GET /notifications", "POST /notifications/{notification_id}/read"],
  "POST /tasks/{task_id}/timer": ["GET /tasks", "GET /tasks/{task_id}", "GET /notifications"],
  "POST /tasks/{task_id}/approve": ["GET /tasks", "GET /tasks/{task_id}", "POST /tasks/{task_id}/reject", "GET /notifications", "POST /notifications/{notification_id}/read"],
  "POST /tasks/{task_id}/reject": ["GET /tasks", "GET /tasks/{task_id}", "POST /tasks/{task_id}/approve", "GET /notifications", "POST /notifications/{notification_id}/read"],
  "POST /tickets": ["GET /tickets", "GET /tickets/{ticket_id}", "GET /notifications"],
  "POST /tickets/{ticket_id}/accept": ["GET /tickets", "GET /tickets/{ticket_id}", "POST /tickets/{ticket_id}/decline", "GET /notifications"],
  "POST /tickets/{ticket_id}/decline": ["GET /tickets", "GET /tickets/{ticket_id}", "POST /tickets/{ticket_id}/accept", "GET /notifications"],
  "POST /bookings": ["GET /bookings", "GET /bookings/{booking_id}", "GET /availability", "GET /rooms", "GET /customers"],
  "POST /bookings/extract-aadhaar": ["POST /bookings", "GET /bookings", "GET /availability"],
  "DELETE /bookings/{booking_id}": ["GET /bookings", "GET /bookings/{booking_id}"],
  "POST /stays": ["GET /stays", "GET /stays/{stay_id}", "GET /rooms"],
  "PATCH /stays/{stay_id}": ["GET /stays", "GET /stays/{stay_id}"],
  "POST /stays/{stay_id}/check-in": ["GET /stays", "GET /stays/{stay_id}", "GET /rooms"],
  "POST /stays/{stay_id}/check-out": ["GET /stays", "GET /stays/{stay_id}", "GET /rooms"],
  "DELETE /stays/{stay_id}": ["GET /stays", "GET /stays/{stay_id}"],
  "POST /customers": ["GET /customers", "GET /customers/{customer_id}"],
  "PATCH /customers/{customer_id}": ["GET /customers", "GET /customers/{customer_id}"],
  "PATCH /customers/{customer_id}/review": ["GET /customers", "GET /customers/{customer_id}"],
  "DELETE /customers/{customer_id}": ["GET /customers", "GET /customers/{customer_id}"],
  "POST /rooms": ["GET /rooms", "GET /rooms/{room_id}", "GET /floors", "GET /branches"],
  "POST /rooms/bulk": ["GET /rooms", "GET /rooms/{room_id}", "GET /floors", "GET /branches"],
  "PATCH /rooms/{room_id}": ["GET /rooms", "GET /rooms/{room_id}"],
  "POST /rooms/{room_id}/lock": ["GET /rooms", "GET /rooms/{room_id}", "GET /rooms/{room_id}/locks"],
  "POST /rooms/{room_id}/unlock": ["GET /rooms", "GET /rooms/{room_id}", "GET /rooms/{room_id}/locks"],
  "DELETE /rooms/{room_id}": ["GET /rooms", "GET /rooms/{room_id}"],
  "POST /floors": ["GET /floors", "GET /branches", "GET /branches/{branch_id}/layout"],
  "PATCH /floors/{floor_id}": ["GET /floors", "GET /branches/{branch_id}/layout"],
  "DELETE /floors/{floor_id}": ["GET /floors", "GET /branches/{branch_id}/layout"],
  "POST /branches/{branch_id}/room-categories": ["GET /branches/{branch_id}/room-categories", "GET /branches"],
  "PATCH /room-categories/{category_id}": ["GET /branches/{branch_id}/room-categories"],
  "DELETE /room-categories/{category_id}": ["GET /branches/{branch_id}/room-categories"],
  "POST /branches": ["GET /branches", "GET /branches/{branch_id}"],
  "PATCH /branches/{branch_id}": ["GET /branches", "GET /branches/{branch_id}"],
  "DELETE /branches/{branch_id}": ["GET /branches", "GET /branches/{branch_id}"],
  "POST /resources": ["GET /resources", "GET /resources/{resource_id}"],
  "PATCH /resources/{resource_id}": ["GET /resources", "GET /resources/{resource_id}"],
  "POST /resources/{resource_id}/request": ["GET /resources", "GET /resources/{resource_id}", "GET /notifications"],
  "DELETE /resources/{resource_id}": ["GET /resources", "GET /resources/{resource_id}"],
  "POST /employees": ["GET /employees", "GET /employees/{employee_id}", "GET /branches"],
  "PATCH /employees/{employee_id}": ["GET /employees", "GET /employees/{employee_id}"],
  "DELETE /employees/{employee_id}": ["GET /employees", "GET /employees/{employee_id}"],
  "POST /ai/chat": ["POST /ai/chat/stream"],
  "POST /ceos": ["GET /ceos"],
  "POST /notifications/{notification_id}/read": ["GET /notifications"],
};

function expandPairedEndpoints(endpoint) {
  const result = new Set();
  const queue = [endpoint];
  while (queue.length) {
    const current = queue.shift();
    for (const dep of AUTO_PAIRS[current] || []) {
      if (!result.has(dep)) {
        result.add(dep);
        queue.push(dep);
      }
    }
  }
  return result;
}

const ENDPOINT_LOOKUP = (() => {
  const map = new Map();
  for (const group of FEATURE_GROUPS) {
    for (const [endpoint, featureName] of Object.entries(group.items)) {
      map.set(endpoint, { group: group.title, name: featureName });
    }
  }
  return map;
})();

export function summarizePermissions(permissions) {
  const list = Array.isArray(permissions) ? permissions : [];
  if (!list.length) return "No access yet";
  const groups = new Set();
  for (const entry of list) {
    const info = ENDPOINT_LOOKUP.get(entry);
    groups.add(info ? info.group : "Other");
  }
  const groupNames = Array.from(groups).slice(0, 3).join(", ");
  const extra = groups.size > 3 ? ` +${groups.size - 3}` : "";
  return `${list.length} feature${list.length === 1 ? "" : "s"} (${groupNames}${extra})`;
}

export async function loadPermissionOptions() {
  const key = (store.user ? store.user.user_type + ":" + store.user.id : "") + ":" +
    JSON.stringify(isCeo() ? "*" : store.user.permissions || []);
  if (optionsCache && cacheKey === key) return optionsCache;
  cacheKey = key;
  if (isCeo()) {
    try {
      const { data } = await api("GET", "/permission-options");
      optionsCache = data;
    } catch {
      optionsCache = [];
    }
  } else {
    // A non-CEO can only pass on endpoints that they already have.
    optionsCache = (store.user.permissions || []).map((entry) => {
      const [method, ...rest] = String(entry).split(" ");
      return { method, path: rest.join(" "), label: entry };
    });
  }
  return optionsCache;
}

export function renderPermissionPicker(container, selected = []) {
  container.innerHTML = "";
  const available = new Set((optionsCache || []).map((opt) => opt.label));
  const chosen = new Set(selected);
  const boxes = [];
  const groupControllers = [];

  const toolbar = el("div", "permission-toolbar");
  const presetRow = el("div", "actions permission-presets");

  for (const preset of PRESETS) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "ghost";
    btn.textContent = preset.label;
    btn.addEventListener("click", () => {
      const wanted = new Set(preset.endpoints);
      boxes.forEach((box) => {
        box.checked = wanted.has(box.value);
      });
      groupControllers.forEach((sync) => sync());
    });
    presetRow.append(btn);
  }

  const allBtn = document.createElement("button");
  allBtn.type = "button";
  allBtn.className = "ghost";
  allBtn.textContent = "Select all";
  allBtn.addEventListener("click", () => {
    boxes.forEach((box) => {
      box.checked = true;
    });
    groupControllers.forEach((sync) => sync());
  });

  const clearBtn = document.createElement("button");
  clearBtn.type = "button";
  clearBtn.className = "ghost";
  clearBtn.textContent = "Clear";
  clearBtn.addEventListener("click", () => {
    boxes.forEach((box) => {
      box.checked = false;
    });
    groupControllers.forEach((sync) => sync());
  });

  presetRow.append(allBtn, clearBtn);

  const techToggle = el("label", "check-line permission-tech-toggle");
  const techCheck = document.createElement("input");
  techCheck.type = "checkbox";
  techToggle.append(techCheck, document.createTextNode(" Show technical endpoint names"));

  toolbar.append(presetRow, techToggle);

  const groupsWrap = el("div", "permission-groups");
  const assigned = new Set();
  const boxByEndpoint = new Map();

  function applyPairsFor(endpoint) {
    for (const dep of expandPairedEndpoints(endpoint)) {
      const target = boxByEndpoint.get(dep);
      if (target) target.checked = true;
    }
  }

  function buildGroupCard(title, entries) {
    if (!entries.length) return;
    const card = el("div", "permission-group");
    const header = el("label", "permission-group-header");
    const groupCheck = document.createElement("input");
    groupCheck.type = "checkbox";
    const titleSpan = el("span", "permission-group-title", title);
    const countSpan = el("span", "permission-group-count");
    header.append(groupCheck, titleSpan, countSpan);

    const itemsWrap = el("div", "permission-group-items");
    const groupBoxes = [];

    for (const { endpoint, name } of entries) {
      const row = el("label", "check-line permission-item");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.value = endpoint;
      input.checked = chosen.has(endpoint);
      const textWrap = el("span", "permission-item-text");
      const friendly = el("span", "permission-item-name", name);
      const raw = el("code", "permission-item-raw hidden", endpoint);
      textWrap.append(friendly, raw);
      row.append(input, textWrap);
      itemsWrap.append(row);
      boxes.push(input);
      groupBoxes.push(input);
      boxByEndpoint.set(endpoint, input);
    }

    function syncGroupState() {
      const checkedCount = groupBoxes.filter((b) => b.checked).length;
      groupCheck.checked = checkedCount === groupBoxes.length;
      groupCheck.indeterminate = checkedCount > 0 && checkedCount < groupBoxes.length;
      countSpan.textContent = `${checkedCount}/${groupBoxes.length}`;
    }

    groupCheck.addEventListener("change", () => {
      const next = groupCheck.checked;
      groupBoxes.forEach((b) => {
        b.checked = next;
        if (next) applyPairsFor(b.value);
      });
      groupControllers.forEach((sync) => sync());
    });

    groupBoxes.forEach((b) =>
      b.addEventListener("change", () => {
        if (b.checked) applyPairsFor(b.value);
        groupControllers.forEach((sync) => sync());
      })
    );
    syncGroupState();
    groupControllers.push(syncGroupState);

    card.append(header, itemsWrap);
    groupsWrap.append(card);
  }

  for (const group of FEATURE_GROUPS) {
    const entries = [];
    for (const [endpoint, name] of Object.entries(group.items)) {
      if (available.has(endpoint)) {
        entries.push({ endpoint, name });
        assigned.add(endpoint);
      }
    }
    buildGroupCard(group.title, entries);
  }

  const otherEntries = (optionsCache || [])
    .filter((opt) => !assigned.has(opt.label))
    .map((opt) => ({ endpoint: opt.label, name: opt.label }));
  buildGroupCard("Other", otherEntries);

  if (!boxes.length) {
    groupsWrap.append(el("p", "hint", "No feature permissions available."));
  }

  techCheck.addEventListener("change", () => {
    const show = techCheck.checked;
    groupsWrap.querySelectorAll(".permission-item-raw").forEach((node) => {
      node.classList.toggle("hidden", !show);
    });
  });

  container.append(toolbar, groupsWrap);

  return {
    getSelected: () => boxes.filter((box) => box.checked).map((box) => box.value),
    setSelected: (values) => {
      const wanted = new Set(values || []);
      boxes.forEach((box) => {
        box.checked = wanted.has(box.value);
      });
      groupControllers.forEach((sync) => sync());
    },
  };
}
