# SENTRY

> **An AI-powered webcam security guard that detects intruders, roasts them out loud via a remote smartphone display, and dispatches mugshots

SENTRY turns any Linux machine, standard USB webcam, and spare smartphone into an autonomous room sentry. Built with Python, OpenCV, and Web Speech TTS, it monitors your space in real time, differentiates between trusted faces and intruders, and turns an old phone into an animated, trash-talking AI guard face.

---

## Features

* **Real-Time Face Recognition:** Captures live video from any USB webcam and compares faces against an enrolled whitelist of trusted users.
* **AI Visual Roaster:** Snaps a photo of unrecognized intruders and generates custom, context-aware roasts based on their expression or appearance.
* **Remote "Guard Face" Display:** Streams animated SVG/Canvas eye states (`IDLE`, `SCANNING`, `INTRUDER_ALERT`) to any smartphone browser on your local network and speaks roasts aloud using the Phonon neural TTS engine running in-browser, with Web Speech as a fallback.
* **Instant Discord Alerts:** Automatically posts timestamped intruder snapshots and roast transcripts to a private Discord channel via webhook.
* **Zero Proprietary Hardware Required:** Runs 100% on standard off-the-shelf webcams and browsers—no microcontrollers or custom PCBs needed.

---

## Tech Stack

* **Backend & Vision:** Python 3.10+, FastAPI / Flask, OpenCV (`cv2`), `face_recognition`
* **AI Roast Generation:** Vision-Language API / Local LLM prompt pipeline
* **Frontend ("Guard Face" UI):** HTML5, CSS3, Vanilla JS, WebSockets, Phonon 31M TTS (WASM  in-browser), Web Speech API (fallback)
* **Notifications:** Discord Webhooks

---

## Hardware Setup

1. **Host Server:** Linux machine or Chromebook (Crostini Linux) running the Python backend.
2. **Camera:** Any USB webcam (e.g., Logitech Brio) connected to the host server.
3. **Guard Display:** Any old Android/iOS smartphone mounted near your doorway, pointed at the local server URL in fullscreen browser mode.

---

## Quick Start

### 1. Clone the Repository
```bash
git clone https://github.com/Voidhunter44/sentry
cd sentry
```

### 2. Install Dependencies
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## 3. Install the TTS Model
```bash
Install the TTS engine:
npm install phonon-tts
mkdir -p static/phonon && cp -r node_modules/phonon-tts/. static/phonon/
(first alert downloads the 64 MB voice model once, then it's cached in the browser)
```


### 4. Configure Environment Variables
Create a `.env` file in the root directory:
```env
DISCORD_WEBHOOK_URL=https://discord.com
ROAST_API_KEY=your_ai_api_key_here
CAMERA_INDEX=0
COOLDOWN_SECONDS=15
```

### 5. Enroll Trusted Faces
Drop clear, front-facing photos of yourself (and anyone else allowed in your room) into the `trusted_faces/` directory:
```text
sentry/
└── trusted_faces/
    ├── owner.jpg
    └── sibling.jpg
```

### 6. Run the Server
```bash
python app.py
```

### 6. Connect Your Smartphone Guard Display
1. Find your Linux server's local IP address (`hostname -I`).
2. Open Chrome/Safari on your spare phone and navigate to `http://<YOUR_SERVER_IP>:8000`.
3. Tap **"Arm Sentry"** (enables browser audio permissions for TTS) and mount the phone by your door.

---

## Project Structure

```text
sentry/
├── app.py                  # Main FastAPI/Flask server & WebSocket broadcaster
├── vision.py               # OpenCV webcam capture & face recognition pipeline
├── roaster.py              # AI roast generator & Discord webhook dispatcher
├── trusted_faces/          # Whitelisted face images
├── captures/               # Local log of intruder snapshots (gitignored)
├── static/
│   ├── face.js             # Animated guard eyes & Phonon TTS handler
│   ├── style.css           # Fullscreen HUD styling
│   └── phonon/ # Vendored phonon-tts engine
├── templates/
│   └── index.html          # Mobile "Guard Face" interface
├── requirements.txt
└── README.md
```

---

## Roadmap

- [ ] Real-time USB webcam capture & face detection
- [ ] Whitelist face recognition (`trusted_faces/`)
- [ ] Animated mobile browser "Guard Face" UI with Web Speech TTS
- [ ] AI vision-based outfit/expression roast generator
- [ ] Discord webhook alert integration with snapshot uploads
- [ ] Web dashboard for viewing intrusion logs & adjusting sensitivity

---

## License

MIT License — feel free to fork, modify, and deploy your own room guard.



## Demo

Live browser demo (simulated faces, no camera needed): https://voidhunter44.github.io/Sentry/

## Screenshots

<p align="center">
  <img src="docs/images/guard-disarmed.png" width="45%" alt="Disarmed">
    <img src="docs/images/guard-normal.png" width="45%" alt="Guarding">
    </p>
    <p align="center">
      <img src="docs/images/guard-roast.png" width="45%" alt="Intruder alert with roast">
        <img src="docs/images/dashboard-intruder.png" width="45%" alt="Dashboard intruder detection">
        </p>
        <p align="center">
          <img src="docs/images/dashboard-trusted.png" width="45%" alt="Dashboard trusted face">
          </p>