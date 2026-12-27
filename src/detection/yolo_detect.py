from __future__ import annotations

from collections import Counter, defaultdict, deque
from datetime import datetime
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Thread
import re
import time
from typing import Optional

import cv2
import easyocr
import numpy as np
from ultralytics import YOLO

try:
    import winsound
except ImportError:  # pragma: no cover - non-Windows fallback
    winsound = None

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None

from src.database.db import (
    get_active_session,
    get_active_sessions,
    get_latest_session,
    vehicle_entry,
    vehicle_exit,
)
from src.parking.manager import ParkingManager

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CAPTURES_DIR = (PROJECT_ROOT / "captures").resolve()
VEHICLE_MODEL_PATH = PROJECT_ROOT / "yolov8n.pt"
PLATE_MODEL_PATH = PROJECT_ROOT / "models" / "best.pt"

VEHICLE_CLASSES = {"car", "motorcycle", "bus", "truck"}

# Timing & debounce parameters
VEHICLE_INTERVAL = 0.25
PLATE_INTERVAL = 0.12
OCR_INTERVAL = 0.35
VOTE_WINDOW_SECONDS = 2.0
VOTE_MIN_FRAMES = 5
VOTE_EARLY_FRAMES = 3
VOTE_EARLY_AGE = 1.2
COOLDOWN = 8.0
HUD_DISPLAY_SECONDS = 5.0

ALLOWLIST = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
PLATE_PATTERN = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z]{1,2}[0-9]{4}$")

DIGIT_TO_LETTER = {
    "0": "O",
    "1": "I",
    "2": "Z",
    "5": "S",
    "6": "G",
    "8": "B",
}
LETTER_TO_DIGIT = {
    "O": "0",
    "Q": "0",
    "D": "0",
    "I": "1",
    "L": "1",
    "Z": "2",
    "S": "5",
    "G": "6",
    "B": "8",
}

# BGR colors for OpenCV HUD banners
COLOR_GREEN = (34, 139, 34)
COLOR_AMBER = (0, 165, 255)
COLOR_RED = (0, 0, 200)


def save_plate_capture(
    plate_crop: Optional[np.ndarray],
    prefix: str,
    plate: str,
) -> Optional[str]:
    """Save raw cropped plate image to `captures/` with strict path-traversal safety."""
    if plate_crop is None or plate_crop.size == 0:
        return None

    safe_prefix = re.sub(r"[^a-z0-9_]", "", prefix.strip().lower())
    safe_plate = re.sub(r"[^A-Z0-9]", "", plate.strip().upper())
    if not safe_prefix or not safe_plate:
        return None

    captures_root = CAPTURES_DIR.resolve()
    captures_root.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
    filename = f"{safe_prefix}_{safe_plate}_{ts}.jpg"
    target = (captures_root / filename).resolve()
    if not target.is_relative_to(captures_root):
        raise ValueError(f"Unsafe capture path outside captures/: {target}")

    if cv2.imwrite(str(target), plate_crop):
        return f"captures/{filename}"
    return None


def _audio_worker(event_type: str, spoken_text: Optional[str]) -> None:
    """Play non-blocking audio chime and optional TTS speech in background."""
    try:
        if winsound is not None:
            if event_type == "entry":
                winsound.Beep(880, 110)
                winsound.Beep(1175, 160)
            elif event_type == "verified":
                winsound.Beep(784, 110)
                winsound.Beep(1047, 180)
            else:
                winsound.Beep(440, 200)
                winsound.Beep(330, 240)
    except Exception:
        pass

    if pyttsx3 is not None and spoken_text:
        try:
            engine = pyttsx3.init()
            engine.say(spoken_text)
            engine.runAndWait()
        except Exception:
            pass


def play_audio_cue(event_type: str, spoken_text: Optional[str] = None) -> None:
    """Trigger a daemon audio cue without blocking the OpenCV camera loop."""
    Thread(target=_audio_worker, args=(event_type, spoken_text), daemon=True).start()


def crop_plate_with_padding(
    frame: np.ndarray,
    box: tuple[int, int, int, int],
    pad_ratio: float = 0.06,
) -> np.ndarray:
    """Crop the detected plate region with 5-8% padding clamped to frame bounds."""
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = box
    box_w = max(1, x2 - x1)
    box_h = max(1, y2 - y1)
    pad_x = int(round(box_w * pad_ratio))
    pad_y = int(round(box_h * pad_ratio))

    cx1 = max(0, x1 - pad_x)
    cy1 = max(0, y1 - pad_y)
    cx2 = min(width, x2 + pad_x)
    cy2 = min(height, y2 + pad_y)
    return frame[cy1:cy2, cx1:cx2].copy()


def preprocess_plate(plate_crop: np.ndarray) -> np.ndarray:
    """Upscale, normalize contrast with CLAHE, denoise, and apply Otsu thresholding."""
    gray = cv2.cvtColor(plate_crop, cv2.COLOR_BGR2GRAY)
    scale = 3 if gray.shape[0] < 60 else 2
    upscaled = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(upscaled)
    denoised = cv2.bilateralFilter(enhanced, 11, 17, 17)
    _, thresh = cv2.threshold(denoised, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return thresh


def correct_indian_plate(raw_text: str) -> Optional[str]:
    """Apply position-aware Indian HSRP character correction and validate regex."""
    cleaned = re.sub(r"[^A-Z0-9]", "", raw_text.strip().upper())
    if len(cleaned) not in (9, 10):
        return None

    chars = list(cleaned)
    series_length = 1 if len(chars) == 9 else 2
    series_end = 4 + series_length
    letter_indices = [0, 1] + list(range(4, series_end))
    digit_indices = [2, 3] + list(range(series_end, len(chars)))

    for idx in letter_indices:
        chars[idx] = DIGIT_TO_LETTER.get(chars[idx], chars[idx])
    for idx in digit_indices:
        chars[idx] = LETTER_TO_DIGIT.get(chars[idx], chars[idx])

    candidate = "".join(chars)
    if PLATE_PATTERN.fullmatch(candidate):
        return candidate
    return None


class RollingPlateVoter:
    """Keep independent confidence-weighted OCR votes for each plate candidate."""

    def __init__(
        self,
        window_seconds: float = VOTE_WINDOW_SECONDS,
        min_frames: int = VOTE_MIN_FRAMES,
        early_frames: int = VOTE_EARLY_FRAMES,
        early_age: float = VOTE_EARLY_AGE,
    ) -> None:
        self.window_seconds = window_seconds
        self.min_frames = min_frames
        self.early_frames = early_frames
        self.early_age = early_age
        self.candidates: dict[str, deque[tuple[float, float]]] = defaultdict(deque)
        self.last_winning_conf: float = 0.0

    def _prune(self, now: float) -> None:
        expired_plates = []
        for plate, reads in self.candidates.items():
            while reads and (now - reads[0][0]) > self.window_seconds:
                reads.popleft()
            if not reads:
                expired_plates.append(plate)
        for plate in expired_plates:
            del self.candidates[plate]

    def add_and_decide(
        self,
        plate: str,
        confidence: float,
        now: Optional[float] = None,
    ) -> Optional[str]:
        """Record a valid plate read and return the winning plate when consensus is reached."""
        ts = time.monotonic() if now is None else now
        self._prune(ts)
        if not PLATE_PATTERN.fullmatch(plate):
            return None
        reads = self.candidates[plate]
        reads.append((ts, confidence))

        counts = Counter({candidate: len(votes) for candidate, votes in self.candidates.items()})
        eligible = [
            candidate
            for candidate, votes in self.candidates.items()
            if counts[candidate] >= self.min_frames
            or (
                counts[candidate] >= self.early_frames
                and ts - votes[0][0] >= self.early_age
            )
        ]
        if not eligible:
            return None

        best_plate = max(
            eligible,
            key=lambda candidate: (
                sum(conf for _, conf in self.candidates[candidate]),
                counts[candidate],
            ),
        )
        winning_reads = self.candidates.pop(best_plate)
        confidence_total = sum(conf for _, conf in winning_reads)
        self.last_winning_conf = (
            sum(conf * conf for _, conf in winning_reads) / confidence_total
            if confidence_total
            else 0.0
        )
        return best_plate


def process_confirmed_plate(
    plate: str,
    manager: ParkingManager,
    last_processed_time: dict[str, float],
    acknowledged_paid_sessions: set[int],
    plate_crop: Optional[np.ndarray] = None,
    confidence: Optional[float] = None,
    now: Optional[float] = None,
    enable_audio: bool = True,
) -> Optional[tuple[str, tuple[int, int, int], str]]:
    """Execute the 1st-scan entry / 2nd-scan exit / payment verification state machine."""
    current_time = time.time() if now is None else now
    if current_time - last_processed_time.get(plate, 0.0) < COOLDOWN:
        return None

    last_processed_time[plate] = current_time
    print("\nFINAL Plate Confirmed:", plate)

    active = get_active_session(plate)
    if active is not None:
        # Scan 2: Vehicle is currently parked -> capture exit crop, bill, release slot.
        exit_img = save_plate_capture(plate_crop, "exit", plate)
        result = vehicle_exit(plate, exit_image=exit_img, exit_conf=confidence)
        manager.release_slot(plate)
        banner = (
            f"EXIT BILLED | Plate: {plate} | Duration: {result['duration_str']} "
            f"| Fee: ₹{result['amount']:.2f} — Awaiting Payment"
        )
        print(banner.replace("₹", "INR ").replace("—", "-"))
        if enable_audio:
            play_audio_cue("billed", "Exit recorded. Please complete payment")
        return banner, COLOR_AMBER, "CLOSED"

    latest = get_latest_session(plate)
    if latest is not None and latest["exit_time"] is not None:
        if int(latest["paid"] or 0) == 0:
            # Scan 3+: Exited session with unpaid bill -> block gate.
            result = vehicle_exit(plate)
            banner = f"EXIT BLOCKED | Payment Pending: Rs.{result['amount']:.2f}"
            print(banner)
            if enable_audio:
                play_audio_cue("blocked", "Exit blocked. Please complete payment")
            return banner, COLOR_RED, "CLOSED"

        if latest["id"] not in acknowledged_paid_sessions:
            # Scan after payment: Verify payment and open gate once.
            acknowledged_paid_sessions.add(latest["id"])
            manager.release_slot(plate)
            banner = "PAYMENT VERIFIED | Gate OPEN - Have a safe trip!"
            print(banner)
            if enable_audio:
                play_audio_cue("verified", "Payment verified. Gate open")
            return banner, COLOR_GREEN, "OPEN"

    # Scan 1 (or returning vehicle after payment was already acknowledged + cooldown):
    slot = manager.assign_slot(plate)
    if slot is None:
        banner = f"PARKING FULL | No slots available for {plate}"
        print(banner)
        if enable_audio:
            play_audio_cue("blocked", "Parking full")
        return banner, COLOR_RED, "CLOSED"

    entry_img = save_plate_capture(plate_crop, "entry", plate)
    session = vehicle_entry(plate, slot, entry_image=entry_img, entry_conf=confidence)
    if session is None:
        manager.sync_from_db(get_active_sessions())
        existing = get_active_session(plate)
        if existing is not None:
            banner = f"ENTRY BLOCKED | Already Parked: {plate} | Slot: #{existing['slot']}"
        else:
            banner = f"ENTRY NOT COMPLETED | Plate: {plate}"
        print(banner)
        return banner, COLOR_RED, "CLOSED"
    banner = f"ENTRY GRANTED | Plate: {plate} | Slot: #{slot}"
    print(banner)
    if enable_audio:
        play_audio_cue("entry", f"Welcome, Slot {slot} assigned")
    return banner, COLOR_GREEN, "OPEN"


def draw_hud_banner(
    frame: np.ndarray,
    text: str,
    color: tuple[int, int, int],
) -> None:
    """Render a high-contrast status banner across the top of the OpenCV frame."""
    width = frame.shape[1]
    display_text = text.replace("₹", "Rs.").replace("—", "-")
    cv2.rectangle(frame, (0, 0), (width, 46), color, -1)
    cv2.putText(
        frame,
        display_text,
        (14, 30),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.62,
        (255, 255, 255),
        2,
        cv2.LINE_AA,
    )


def draw_boom_barrier(frame: np.ndarray, barrier_state: str) -> None:
    """Render a visual boom barrier graphic along the bottom of the OpenCV feed."""
    height, width = frame.shape[:2]
    bar_top = height - 52
    if barrier_state == "OPEN":
        cv2.rectangle(frame, (0, bar_top), (width, height), (24, 110, 24), -1)
        # Raised barrier arm indicator on the left
        cv2.line(frame, (26, height - 10), (54, bar_top + 8), (120, 255, 120), 6)
        cv2.putText(
            frame,
            "[=== GATE BARRIER: OPEN ===]",
            (80, height - 18),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
    else:
        cv2.rectangle(frame, (0, bar_top), (width, height), (0, 0, 150), -1)
        # Closed horizontal red-and-white striped arm indicator
        for x in range(16, 76, 16):
            cv2.line(frame, (x, height - 26), (x + 8, height - 26), (255, 255, 255), 5)
        cv2.putText(
            frame,
            "[XXX GATE BARRIER: CLOSED - PAYMENT PENDING XXX]",
            (92, height - 18),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.62,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )


def main() -> None:
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    total_slots = int(input("Enter total parking slots (1-500): "))
    if not (1 <= total_slots <= 500):
        raise ValueError(f"total_slots must be between 1 and 500, got {total_slots}")
    manager = ParkingManager(total_slots)
    manager.sync_from_db(get_active_sessions())
    print(f"Synced ParkingManager from DB: {manager.get_status()}")

    vehicle_model = YOLO(str(VEHICLE_MODEL_PATH))
    plate_model = YOLO(str(PLATE_MODEL_PATH))
    reader = easyocr.Reader(["en"], gpu=False)

    cap = cv2.VideoCapture(0)
    voter = RollingPlateVoter()
    last_processed_time: dict[str, float] = {}
    acknowledged_paid_sessions: set[int] = set()

    ocr_jobs: Queue[Optional[np.ndarray]] = Queue(maxsize=1)
    ocr_results: Queue[tuple[np.ndarray, np.ndarray, Optional[str], float]] = Queue(maxsize=1)

    def ocr_worker() -> None:
        """Run preprocessing and EasyOCR off the main UI thread."""
        while True:
            plate_crop = ocr_jobs.get()
            if plate_crop is None:
                return
            try:
                thresh = preprocess_plate(plate_crop)
                candidates = reader.readtext(thresh, allowlist=ALLOWLIST)
                best_text: Optional[str] = None
                best_prob = 0.0

                for _, raw_text, prob in candidates:
                    corrected = correct_indian_plate(raw_text)
                    if corrected and prob >= 0.45 and prob > best_prob:
                        best_text, best_prob = corrected, float(prob)

                while True:
                    try:
                        ocr_results.get_nowait()
                    except Empty:
                        break
                ocr_results.put_nowait((plate_crop, thresh, best_text, best_prob))
            except Exception as error:
                print(f"OCR failed: {error}")

    Thread(target=ocr_worker, daemon=True).start()

    last_vehicle_time = 0.0
    last_plate_time = 0.0
    last_ocr_time = 0.0
    latest_plate_boxes: list[tuple[int, int, int, int]] = []
    latest_vehicle_boxes: list[tuple[str, int, int, int, int]] = []
    latest_raw_crop: Optional[np.ndarray] = None
    latest_processed_plate: Optional[np.ndarray] = None
    latest_text: Optional[str] = None
    latest_conf = 0.0

    hud_text: Optional[str] = None
    hud_color = COLOR_GREEN
    barrier_state = "OPEN"
    hud_expires_at = 0.0

    no_plate_preview = np.zeros((120, 500), dtype=np.uint8)
    cv2.putText(
        no_plate_preview,
        "Waiting for a plate...",
        (35, 70),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.8,
        255,
        2,
    )

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                print("Failed to grab frame")
                break

            now = time.monotonic()

            if now - last_vehicle_time >= VEHICLE_INTERVAL:
                vehicle_results = vehicle_model(frame, verbose=False)[0]
                latest_vehicle_boxes = []
                for box in vehicle_results.boxes:
                    class_id = int(box.cls[0])
                    label = vehicle_model.names[class_id]
                    if label in VEHICLE_CLASSES:
                        latest_vehicle_boxes.append((label, *map(int, box.xyxy[0])))
                last_vehicle_time = now

            if now - last_plate_time >= PLATE_INTERVAL:
                plate_results = plate_model(frame, verbose=False)[0]
                plate_candidates = [
                    (float(box.conf[0]), tuple(map(int, box.xyxy[0])))
                    for box in plate_results.boxes
                ]
                plate_candidates.sort(reverse=True, key=lambda item: item[0])
                latest_plate_boxes = [coords for _, coords in plate_candidates]
                if not latest_plate_boxes:
                    latest_text = None
                    latest_conf = 0.0
                last_plate_time = now

            for label, x1, y1, x2, y2 in latest_vehicle_boxes:
                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                cv2.putText(
                    frame,
                    label,
                    (x1, max(25, y1 - 10)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.8,
                    (0, 255, 0),
                    2,
                )

            if latest_plate_boxes and now - last_ocr_time >= OCR_INTERVAL:
                plate_crop = crop_plate_with_padding(frame, latest_plate_boxes[0])
                if plate_crop.size:
                    try:
                        ocr_jobs.put_nowait(plate_crop)
                        last_ocr_time = now
                    except Full:
                        pass

            for idx, (x1, y1, x2, y2) in enumerate(latest_plate_boxes):
                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 0, 255), 2)
                if idx == 0 and latest_text:
                    label = f"{latest_text} ({latest_conf:.0%})"
                    cv2.putText(
                        frame,
                        label,
                        (x1, max(70, y1 - 10)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.85,
                        (0, 255, 255),
                        2,
                    )

            try:
                while True:
                    latest_raw_crop, latest_processed_plate, text, conf = ocr_results.get_nowait()
                    if not text:
                        continue

                    latest_text = text
                    latest_conf = conf
                    confirmed = voter.add_and_decide(text, conf, now=now)
                    if confirmed is None:
                        continue

                    outcome = process_confirmed_plate(
                        confirmed,
                        manager,
                        last_processed_time,
                        acknowledged_paid_sessions,
                        plate_crop=latest_raw_crop,
                        confidence=voter.last_winning_conf or conf,
                    )
                    if outcome is not None:
                        hud_text, hud_color, barrier_state = outcome
                        hud_expires_at = now + HUD_DISPLAY_SECONDS
            except Empty:
                pass

            if hud_text and now < hud_expires_at:
                draw_hud_banner(frame, hud_text, hud_color)
            draw_boom_barrier(frame, barrier_state)

            if latest_processed_plate is not None and latest_plate_boxes:
                cv2.imshow("Processed Plate", latest_processed_plate)
            else:
                cv2.imshow("Processed Plate", no_plate_preview)

            cv2.imshow("Smart Parking System", frame)

            if cv2.waitKey(1) & 0xFF == ord("q"):
                break

    except KeyboardInterrupt:
        print("\nStopping camera...")

    finally:
        try:
            ocr_jobs.put_nowait(None)
        except Full:
            pass
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
