/* SENTRY dashboard: status, arm/disarm, settings, alert log. */
(function () {
  "use strict";

  function api(path, options) {
    options = options || {};
    options.headers = Object.assign(
      { "Content-Type": "application/json" },
      options.headers || {});
    return fetch(path, options).then(function (r) {
      if (r.status === 401) {
        window.location = "/login";
        throw new Error("login required");
      }
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    });
  }

  function refreshStatus() {
    api("/api/status").then(function (s) {
      document.getElementById("state").textContent =
        s.state + (s.armed ? " (armed)" : "");
      document.getElementById("cooldown").value = s.cooldown_seconds;
    }).catch(function () {
      document.getElementById("state").textContent = "unreachable";
    });
  }

  function refreshAlerts() {
    api("/api/alerts").then(function (data) {
      var ul = document.getElementById("alerts");
      ul.innerHTML = "";
      data.alerts.slice().reverse().forEach(function (a) {
        var li = document.createElement("li");
        var ts = document.createElement("span");
        ts.className = "ts";
        ts.textContent = a.ts || "";
        li.appendChild(ts);
        li.appendChild(document.createTextNode(
          (a.kind || "event") + " - " + (a.roast || a.detail || "")));
        ul.appendChild(li);
      });
      if (!data.alerts.length) {
        var li = document.createElement("li");
        li.textContent = "No alerts yet.";
        ul.appendChild(li);
      }
    }).catch(function () { /* keep old list */ });
  }

  document.getElementById("arm").onclick = function () {
    api("/api/arm", { method: "POST", body: "{}" }).then(refreshStatus);
  };
  document.getElementById("disarm").onclick = function () {
    api("/api/disarm", { method: "POST", body: "{}" }).then(refreshStatus);
  };
  document.getElementById("testalert").onclick = function () {
    api("/api/test/alert", { method: "POST", body: "{}" })
      .then(function () { refreshStatus(); refreshAlerts(); });
  };
  document.getElementById("savecfg").onclick = function () {
    var body = {
      cooldown_seconds: Number(document.getElementById("cooldown").value),
      sensitivity: Number(document.getElementById("sensitivity").value)
    };
    api("/api/config", { method: "POST", body: JSON.stringify(body) })
      .then(function () {
        document.getElementById("cfgmsg").textContent = "saved";
        refreshStatus();
      })
      .catch(function (e) {
        document.getElementById("cfgmsg").textContent = String(e);
      });
  };

  refreshStatus();
  refreshAlerts();
  setInterval(refreshStatus, 5000);
  setInterval(refreshAlerts, 5000);
})();
