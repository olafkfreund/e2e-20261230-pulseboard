"use strict";

(function () {
  const REFRESH_MS = 3000;

  const els = {
    message: document.getElementById("message"),
    form: document.getElementById("add-form"),
    monitorsBody: document.getElementById("monitors-body"),
    monitorsEmpty: document.getElementById("monitors-empty"),
    incidentsList: document.getElementById("incidents-list"),
    incidentsEmpty: document.getElementById("incidents-empty"),
    refreshed: document.getElementById("refreshed"),
    sum: {
      total: document.getElementById("sum-total"),
      up: document.getElementById("sum-up"),
      down: document.getElementById("sum-down"),
      unknown: document.getElementById("sum-unknown"),
      paused: document.getElementById("sum-paused"),
    },
  };

  let refreshing = false;

  // ---- messages -----------------------------------------------------------

  function showMessage(text, kind) {
    els.message.textContent = text;
    els.message.className = "message " + (kind === "info" ? "message-info" : "message-error");
    els.message.hidden = false;
  }

  function clearMessage() {
    els.message.textContent = "";
    els.message.hidden = true;
  }

  // Turn an API error "detail" (string, or FastAPI validation list) into text.
  function detailToText(detail) {
    if (typeof detail === "string") {
      return detail;
    }
    if (Array.isArray(detail)) {
      return detail
        .map(function (item) {
          if (item && typeof item === "object") {
            const msg = typeof item.msg === "string" ? item.msg : JSON.stringify(item);
            const loc = Array.isArray(item.loc)
              ? item.loc.filter(function (p) { return p !== "body"; }).join(".")
              : "";
            return loc ? loc + ": " + msg : msg;
          }
          return String(item);
        })
        .join("; ");
    }
    if (detail === undefined || detail === null) {
      return "";
    }
    return JSON.stringify(detail);
  }

  // ---- HTTP ---------------------------------------------------------------

  class ApiError extends Error {}

  async function api(method, path, body) {
    const options = { method: method, headers: { Accept: "application/json" } };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, options);
    } catch (err) {
      throw new ApiError("Cannot reach the server.");
    }
    if (response.status === 204) {
      return null;
    }
    let data = null;
    const text = await response.text();
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (err) {
        data = null;
      }
    }
    if (!response.ok) {
      const reason = data && typeof data === "object" ? detailToText(data.detail) : "";
      throw new ApiError(reason || "Request failed (" + response.status + ").");
    }
    return data;
  }

  // ---- DOM helpers (createElement + textContent only) ----------------------

  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    if (className) {
      node.className = className;
    }
    return node;
  }

  function clear(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function formatTime(iso) {
    if (!iso) {
      return "never";
    }
    const date = new Date(iso);
    return isNaN(date.getTime()) ? String(iso) : date.toLocaleString();
  }

  // ---- rendering ----------------------------------------------------------

  function renderSummary(summary) {
    ["total", "up", "down", "unknown", "paused"].forEach(function (key) {
      const value = summary && summary[key] !== undefined ? summary[key] : 0;
      els.sum[key].textContent = String(value);
    });
  }

  function actionButton(label, className, handler) {
    const button = el("button", label, className);
    button.type = "button";
    button.addEventListener("click", function () {
      button.disabled = true;
      Promise.resolve(handler()).finally(function () {
        button.disabled = false;
      });
    });
    return button;
  }

  function monitorPath(id, suffix) {
    return "/api/monitors/" + encodeURIComponent(id) + (suffix || "");
  }

  function renderMonitors(monitors) {
    clear(els.monitorsBody);
    els.monitorsEmpty.hidden = monitors.length > 0;
    monitors.forEach(function (m) {
      const row = el("tr");
      if (m.paused) {
        row.className = "row-paused";
      }
      row.appendChild(el("td", m.name, "cell-name"));
      row.appendChild(el("td", m.url, "cell-url"));

      const stateCell = el("td");
      const state = ["up", "down", "unknown"].indexOf(m.state) >= 0 ? m.state : "unknown";
      stateCell.appendChild(el("span", state, "badge badge-" + state));
      if (m.paused) {
        stateCell.appendChild(document.createTextNode(" "));
        stateCell.appendChild(el("span", "paused", "badge badge-paused"));
      }
      row.appendChild(stateCell);

      row.appendChild(el("td", formatTime(m.last_checked_at)));
      row.appendChild(el("td", m.paused ? "yes" : "no"));

      const actions = el("td", null, "cell-actions");
      if (m.paused) {
        actions.appendChild(actionButton("Resume", "btn", function () {
          return runAction("POST", monitorPath(m.id, "/resume"));
        }));
      } else {
        actions.appendChild(actionButton("Pause", "btn", function () {
          return runAction("POST", monitorPath(m.id, "/pause"));
        }));
      }
      actions.appendChild(actionButton("Delete", "btn btn-danger", function () {
        if (!window.confirm("Delete monitor “" + m.name + "” and its history?")) {
          return null;
        }
        return runAction("DELETE", monitorPath(m.id));
      }));
      row.appendChild(actions);

      els.monitorsBody.appendChild(row);
    });
  }

  function renderIncidents(incidents, monitors) {
    const names = new Map();
    monitors.forEach(function (m) {
      names.set(m.id, m.name);
    });
    clear(els.incidentsList);
    els.incidentsEmpty.hidden = incidents.length > 0;
    incidents.forEach(function (inc) {
      const item = el("li", null, "incident");
      const name = names.has(inc.monitor_id)
        ? names.get(inc.monitor_id)
        : "Monitor #" + inc.monitor_id;
      item.appendChild(el("span", "down", "badge badge-down"));
      item.appendChild(document.createTextNode(" "));
      item.appendChild(el("strong", name));
      item.appendChild(document.createTextNode(" — since " + formatTime(inc.started_at)));
      els.incidentsList.appendChild(item);
    });
  }

  // ---- actions ------------------------------------------------------------

  async function refresh() {
    if (refreshing) {
      return;
    }
    refreshing = true;
    try {
      const results = await Promise.all([
        api("GET", "/api/summary"),
        api("GET", "/api/monitors"),
        api("GET", "/api/incidents?open=true"),
      ]);
      const monitors = Array.isArray(results[1]) ? results[1] : [];
      const incidents = Array.isArray(results[2]) ? results[2] : [];
      renderSummary(results[0]);
      renderMonitors(monitors);
      renderIncidents(incidents, monitors);
      els.refreshed.textContent = new Date().toLocaleTimeString();
    } catch (err) {
      showMessage(err instanceof ApiError ? err.message : "Could not refresh: " + err, "error");
    } finally {
      refreshing = false;
    }
  }

  async function runAction(method, path, body) {
    try {
      const result = await api(method, path, body);
      clearMessage();
      await refresh();
      return result === null ? true : result;
    } catch (err) {
      showMessage(err instanceof ApiError ? err.message : String(err), "error");
      return null;
    }
  }

  // Send whole numbers as ints; anything else as-is so the server explains the problem.
  function intOrRaw(value) {
    const trimmed = String(value === null ? "" : value).trim();
    if (trimmed === "") {
      return undefined;
    }
    return /^-?\d+$/.test(trimmed) ? parseInt(trimmed, 10) : trimmed;
  }

  els.form.addEventListener("submit", async function (event) {
    event.preventDefault();
    const data = new FormData(els.form);
    const body = { name: String(data.get("name") || ""), url: String(data.get("url") || "") };
    const interval = intOrRaw(data.get("interval_seconds"));
    const timeout = intOrRaw(data.get("timeout_seconds"));
    if (interval !== undefined) {
      body.interval_seconds = interval;
    }
    if (timeout !== undefined) {
      body.timeout_seconds = timeout;
    }
    const submit = els.form.querySelector("button[type=submit]");
    submit.disabled = true;
    try {
      const created = await runAction("POST", "/api/monitors", body);
      if (created && typeof created === "object") {
        els.form.elements.namedItem("name").value = "";
        els.form.elements.namedItem("url").value = "";
        showMessage("Added monitor “" + created.name + "”.", "info");
      }
    } finally {
      submit.disabled = false;
    }
  });

  refresh();
  setInterval(refresh, REFRESH_MS);
})();
