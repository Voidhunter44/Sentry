/* SENTRY guard face: /ws over the session cookie, Web Speech TTS.
 * The Arm tap doubles as the user gesture that unlocks mobile audio. */
(function () {
  "use strict";
  var body = document.body;
  var statusEl = document.getElementById("status");
  var saidEl = document.getElementById("said");
  var btn = document.getElementById("arm");
  var armed = false;
  var ws = null;

  var LABELS = {
    disarmed: "DISARMED",
    idle: "GUARDING",
    scanning: "SCANNING",
    unknown_alert: "WHO GOES THERE"
  };

  function setState(state) {
    body.className = state;
    statusEl.textContent = LABELS[state] || state;
    armed = state !== "disarmed";
    btn.textContent = armed ? "Disarm Sentry" : "Arm Sentry";
  }

  function speak(text) {
    try {
      var u = new SpeechSynthesisUtterance(text);
      u.rate = 0.95;
      u.pitch = 0.7;
      window.speechSynthesis.speak(u);
    } catch (e) { /* audio unavailable; text still shows */ }
    saidEl.textContent = "\u201C" + text + "\u201D";
  }

  function connect() {
    var proto = location.protocol === "https:" ? "wss://" : "ws://";
    ws = new WebSocket(proto + location.host + "/ws");
    ws.onmessage = function (ev) {
      var m;
      try { m = JSON.parse(ev.data); } catch (e) { return; }
      if (m.type === "state") setState(m.state);
      if (m.type === "roast") speak(m.text);
    };
    ws.onclose = function () {
      statusEl.textContent = "CONNECTION LOST";
      setTimeout(connect, 2000);
    };
  }

  btn.onclick = function () {
    try {
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(new SpeechSynthesisUtterance(" "));
    } catch (e) { /* ignore */ }
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: armed ? "disarm" : "arm" }));
    }
  };

  connect();
})();
