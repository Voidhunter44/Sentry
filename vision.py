from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Optional

logger = logging.getLogger("sentry.vision")


@dataclass
class VisionEvent:
    kind: str  # "face_detected" | "trusted_face" | "unknown_face"
    snapshot_jpeg: Optional[bytes] = None
    detail: str = ""


class VisionPipeline:
    def __init__(self, camera_index: int = 0, trusted_faces_dir: str = "trusted_faces",
                 poll_seconds: float = 0.5, match_tolerance: float = 0.55,
                 min_face_px: int = 60):
        self.camera_index = int(camera_index)
        self.trusted_faces_dir = Path(trusted_faces_dir)
        self.poll_seconds = float(poll_seconds)
        self.match_tolerance = float(match_tolerance)
        self.min_face_px = int(min_face_px)
        self._queue: "queue.Queue[VisionEvent]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._annotated: Optional[bytes] = None
        self._annotated_lock = threading.Lock()

    async def start(self) -> None:
        import cv2
        cap = cv2.VideoCapture(self.camera_index)
        if not cap.isOpened():
            cap.release()
            raise RuntimeError(f"cannot open camera index {self.camera_index}")
        cap.release()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="sentry-vision",
                                        daemon=True)
        self._thread.start()
        logger.info("vision pipeline started (camera index %s)", self.camera_index)

    async def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
            self._thread = None

    def set_sensitivity(self, min_face_px: int) -> None:
        if min_face_px < 20:
            raise ValueError("min_face_px must be >= 20")
        self.min_face_px = int(min_face_px)

    def latest_annotated_jpeg(self) -> Optional[bytes]:
        with self._annotated_lock:
            return self._annotated

    def _annotate(self, frame: Any, faces: Any, kind: str, detail: str) -> None:
        import cv2
        colors = {"trusted_face": (60, 220, 60), "unknown_face": (60, 60, 230),
                  "face_detected": (60, 200, 240)}
        color = colors.get(kind, (200, 200, 200))
        label = {"trusted_face": "TRUSTED", "unknown_face": "INTRUDER",
                 "face_detected": "FACE"}.get(kind, "")
        for (x, y, w, h) in faces:
            cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
            if label:
                cv2.putText(frame, label, (x, max(y - 8, 12)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
        if len(faces):
            self._draw_landmarks(frame, faces)
        jpeg = self._encode_jpeg(frame)
        if jpeg is not None:
            with self._annotated_lock:
                self._annotated = jpeg

    def _draw_landmarks(self, frame: Any, faces: Any) -> None:
        import cv2
        try:
            import face_recognition
        except ImportError:
            return
        x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
        rgb = frame[:, :, ::-1]
        try:
            marks = face_recognition.face_landmarks(rgb, [(y, x + w, y + h, x)])
        except Exception:
            return
        if not marks:
            return
        for feature in marks[0].values():
            for px, py in feature:
                cv2.circle(frame, (px, py), 1, (240, 240, 240), -1)

    async def events(self) -> AsyncIterator[VisionEvent]:
        while True:
            event = await asyncio.to_thread(self._queue.get)
            yield event

    def _load_trusted_encodings(self) -> list:
        try:
            import face_recognition
        except ImportError:
            logger.info("face_recognition not installed; detection only, "
                        "every face will be UNKNOWN")
            return []
        encodings = []
        if not self.trusted_faces_dir.is_dir():
            logger.info("no trusted_faces/ directory; every face will be UNKNOWN")
            return []
        for path in sorted(self.trusted_faces_dir.iterdir()):
            if path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
                continue
            try:
                image = face_recognition.load_image_file(str(path))
                found = face_recognition.face_encodings(image)
                if found:
                    encodings.append(found[0])
                    logger.info("enrolled a trusted face from %s", path.name)
                else:
                    logger.warning("no face found in %s; skipped", path.name)
            except Exception:
                logger.exception("failed to enroll %s", path.name)
        if not encodings:
            logger.info("no trusted faces enrolled; every face will be UNKNOWN")
        return encodings

    def _run(self) -> None:
        import cv2
        trusted = self._load_trusted_encodings()
        cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        cap = cv2.VideoCapture(self.camera_index)
        try:
            face_present = False
            unknown_streak = 0
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    time.sleep(1.0)
                    continue
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                faces = cascade.detectMultiScale(
                    gray, scaleFactor=1.1, minNeighbors=5,
                    minSize=(self.min_face_px, self.min_face_px))
                if len(faces) == 0:
                    face_present = False
                    unknown_streak = 0
                    self._annotate(frame, (), "", "")
                    time.sleep(self.poll_seconds)
                    continue
                if not face_present:
                    face_present = True
                    self._emit(VisionEvent(kind="face_detected",
                                           detail="motion_face_seen"))
                kind, detail = self._classify(frame, trusted)
                self._annotate(frame, faces, kind, detail)
                if kind == "unknown_face":
                    unknown_streak += 1
                else:
                    unknown_streak = 0
                if kind == "unknown_face" and unknown_streak < 3:
                    time.sleep(self.poll_seconds)
                    continue
                snapshot = self._encode_jpeg(frame)
                self._emit(VisionEvent(kind=kind, snapshot_jpeg=snapshot,
                                       detail=detail))
                time.sleep(self.poll_seconds)
        finally:
            cap.release()
            logger.info("vision pipeline stopped")

    def _classify(self, frame: Any, trusted: list) -> tuple:
        if not trusted:
            return "unknown_face", "no_trusted_faces_enrolled"
        try:
            import face_recognition
            rgb = frame[:, :, ::-1].copy()            
            locations = face_recognition.face_locations(rgb)
            encodings = face_recognition.face_encodings(rgb, locations)
            for encoding in encodings:
                matches = face_recognition.compare_faces(
                    trusted, encoding, tolerance=self.match_tolerance)
                if any(matches):
                    return "trusted_face", "face_matched_whitelist"
            return "unknown_face", "face_not_in_whitelist"
        except Exception:
            logger.exception("face matching failed; reporting UNKNOWN")
            return "unknown_face", "matching_error"

    @staticmethod
    def _encode_jpeg(frame: Any) -> Optional[bytes]:
        import cv2
        ok, buf = cv2.imencode(".jpg", frame)
        return buf.tobytes() if ok else None

    def _emit(self, event: VisionEvent) -> None:
        self._queue.put(event)

