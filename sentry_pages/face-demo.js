(function () {
  "use strict";
  var body = document.body;
  var statusEl = document.getElementById("status");
  var saidEl = document.getElementById("said");
  var btn  = document.getElementById("intruder");
  var busy = false;

  var LABELS = {
    idle: "GUARDING",
    scanning: "SCANNING",
    unknown_alert: "WHO GOES THERE"
  };

  var ROASTS = [
    "Congratulations, you triggered my sensors. Now turn around before I file a formal complaint with management. Bold of you to walk in here without clearance. Did you bring snacks, or just bad decisions? You picked the wrong room, mystery person.",
    "Oh look, someone who doesn't live here. I have already taken your picture and honestly the lighting did you no favors. The door you came through works both ways, I suggest you use it.",
    "Intruder detected. I scanned your face and compared it to everyone who is allowed here, and you know what? Not a single match. Impressive. Leave before I get loud.",
    "You have ten seconds to explain why you are in this room. Just kidding, I don't care. I am a camera with opinions and my opinion is that you should go.",
    "Alert, alert. Unknown person in the room. I would say act natural but that ship has sailed. Your face is saved, your visit is logged, and your presence is no longer welcome.",
    "Well well well. A stranger. In this economy? Turn around, walk out, and tell your friends the eyes on the wall said no."
  ];

  var phonon = null;
  var phononFailed = false;
  var phononLoading = null;

  function loadPhonon() {
    if (phonon) return Promise.resolve(phonon);
    if (phononFailed) return Promise.resolve(null);
    if (!phononLoading) {
      phononLoading = import("https://cdn.jsdelivr.net/npm/phonon-tts@0.9.0/index.js")
        .then(function (m) { return m.PhononTTS.load({ lang: "en", onProgress: function (p) { if (!p.cached && p.total) statusEl.textContent = "VOICE " + Math.round(p.loaded / p.total * 100) + "%"; } }); })
        .then(function (t) { phonon = t; if (statusEl.textContent.slice(0, 5) === "VOICE") setState("idle"); return t; })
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
    if (state !== "unknown_alert") saidEl.textContent = "";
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

  btn.onclick = function () {
    if (busy) return;
    busy = true;
    btn.textContent = "Intruder detected...";
    setState("scanning");
    setTimeout(function () {
      setState("unknown_alert");
      speak(ROASTS[Math.floor(Math.random() * ROASTS.length)]);
      setTimeout(function () {
        setState("idle");
        btn.textContent = "Simulate Intruder";
        busy = false;
      }, 9000);
    }, 1500);
  };
})();
