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

  var phonon = null;
  var phononFailed = false;
  var phononLoading = null;

  function loadPhonon() {
    if (phonon) return Promise.resolve(phonon);
    if (phononFailed) return Promise.resolve(null);
    if (!phononLoading) {
      phononLoading = import("/static/phonon/index.js")
        .then(function (m) { return m.PhononTTS.load({ lang: "en", onProgress: function (p) { if (!p.cached && p.total) statusEl.textContent = "VOICE " + Math.round(p.loaded / p.total * 100) + "%"; } }); })
        .then(function (t) { phonon = t; if (statusEl.textContent.slice(0, 5) === "VOICE") setState(armed ? "idle" : "disarmed"); return t; })
        .catch(function () { phononFailed = true; return null; });
    }
    return phononLoading;
  }

  function fallbackSpeak(text) {
    try {
      var u = new SpeechSynthesisUtterance(text);
      u.rate = 0.95;
      u.pitch = 0.7;
      window.speechSynthesis.speak(u);
    } catch (e) { /* audio unavailable; text still shows */ }
  }

  function setState(state) {
    body.className = state;
    statusEl.textContent = LABELS[state] || state;
    armed = state !== "disarmed";
    btn.textContent = armed ? "Disarm Sentry" : "Arm Sentry";
  }

  function speak(text) {
    saidEl.textContent = "\u201C" + text + "\u201D";
    loadPhonon().then(function (t) {
      if (!t) { fallbackSpeak(text); return; }
      t.synthWav(text).then(function (wav) {
        var a = new Audio(URL.createObjectURL(wav));
        a.play().catch(function () { fallbackSpeak(text); });
      }).catch(function () { fallbackSpeak(text); });
    });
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
    loadPhonon();
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: armed ? "disarm" : "arm" }));
    }
  };

  connect();
})();