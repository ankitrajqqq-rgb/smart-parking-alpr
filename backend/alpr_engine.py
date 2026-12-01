import base64
import re
import threading
import time
from pathlib import Path
from queue import Empty, Full, Queue
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import easyocr
import numpy as np
from ultralytics import YOLO

from backend.manager import ParkingManager

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLATE_PATTERN = r"^[A-Z]{2}[0-9]{2}[A-Z]{1,2}[0-9]{3,4}$"
VEHICLE_CLASSES = ("car", "motorcycle", "bus", "truck")


def preprocess_plate(plate_crop: np.ndarray) -> np.ndarray:
    """Enhance plate contrast via CLAHE + adaptive thresholding for EasyOCR."""
    gray = cv2.cvtColor(plate_crop, cv2.COLOR_BGR2GRAY)
    gray = cv2.bilateralFilter(gray, 11, 17, 17)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(gray)
    thresh = cv2.adaptiveThreshold(
        enhanced,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        15,
        5,
    )
    return cv2.resize(thresh, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)


def format_indian_plate(plate: str) -> str:
    """Format e.g. UP16AB1234 -> UP 16 AB 1234 for display."""
    clean = re.sub(r"[^A-Z0-9]", "", plate.upper())
    match = re.match(r"^([A-Z]{2})([0-9]{2})([A-Z]{1,2})([0-9]{3,4})$", clean)
    if not match:
        return clean
    return " ".join(match.groups())


def encode_image_b64(img: np.ndarray, max_width: int = 360) -> str:
    h, w = img.shape[:2]
    if w > max_width and w > 0:
        scale = max_width / float(w)
        img = cv2.resize(img, (max_width, max(1, int(h * scale))))
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    if not ok:
        return ""
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


class ALPREngine:
    """Multi-source ALPR video & OCR engine wrapping models/best.pt and yolov8n.pt."""

    FRAME_THRESHOLD = 3
    COOLDOWN_SECONDS = 5.0
    VEHICLE_INTERVAL = 0.25
    PLATE_INTERVAL = 0.12
    OCR_INTERVAL = 0.35

    def __init__(
        self,
        manager: ParkingManager,
        on_state_change: Optional[Callable[[], None]] = None,
    ) -> None:
        self.manager = manager
        self.on_state_change = on_state_change

        self.vehicle_model: Optional[YOLO] = None
        self.plate_model: Optional[YOLO] = None
        self.reader: Optional[easyocr.Reader] = None

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._loop_thread: Optional[threading.Thread] = None
        self._ocr_thread: Optional[threading.Thread] = None

        self.ocr_jobs: Queue = Queue(maxsize=1)
        self.ocr_results: Queue = Queue(maxsize=1)

        self.source_mode: str = "simulator"  # 'webcam' | 'media' | 'simulator'
        self.media_path: Optional[Path] = None
        self.media_is_image: bool = False
        self._cap: Optional[cv2.VideoCapture] = None
        self._static_image: Optional[np.ndarray] = None

        self.plate_buffer: Dict[str, int] = {}
        self.last_processed_time: Dict[str, float] = {}

        self.latest_vehicle_boxes: List[Tuple[str, int, int, int, int]] = []
        self.latest_plate_boxes: List[Tuple[int, int, int, int]] = []
        self.latest_text: Optional[str] = None
        self.latest_jpeg: bytes = self._encode_placeholder(
            "SIMULATOR READY",
            "Use Presentation Simulator or switch to Webcam / Media",
        )
        self.latest_detection: Dict[str, Any] = {
            "plate": None,
            "formatted_plate": None,
            "confidence": 0.0,
            "vehicle_type": "car",
            "cropped_plate_b64": None,
            "timestamp": None,
            "event_message": "System initialized. Ready for vehicle detection.",
        }

    def start(self) -> None:
        if self._loop_thread and self._loop_thread.is_alive():
            return
        self._load_models()
        self._stop_event.clear()
        self._ocr_thread = threading.Thread(target=self._ocr_worker, daemon=True)
        self._ocr_thread.start()
        self._loop_thread = threading.Thread(target=self._run_loop, daemon=True)
        self._loop_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self.ocr_jobs.put_nowait(None)
        except Full:
            pass
        with self._lock:
            if self._cap is not None:
                self._cap.release()
                self._cap = None

    def _load_models(self) -> None:
        if self.vehicle_model is None:
            self.vehicle_model = YOLO(str(PROJECT_ROOT / "yolov8n.pt"))
        if self.plate_model is None:
            self.plate_model = YOLO(str(PROJECT_ROOT / "models" / "best.pt"))
        if self.reader is None:
            self.reader = easyocr.Reader(["en"], gpu=False)

    def _ocr_worker(self) -> None:
        """Run CLAHE/adaptive preprocessing and EasyOCR off the main frame loop."""
        while not self._stop_event.is_set():
            try:
                job = self.ocr_jobs.get(timeout=0.5)
            except Empty:
                continue
            if job is None:
                return
            plate_crop, vehicle_type = job
            try:
                thresh = preprocess_plate(plate_crop)
                assert self.reader is not None
                candidates = self.reader.readtext(thresh)
                best_text: Optional[str] = None
                best_prob = 0.0

                for _, raw_text, prob in candidates:
                    cleaned = re.sub(r"[^A-Z0-9]", "", raw_text.strip().upper())
                    if prob >= 0.5 and re.match(PLATE_PATTERN, cleaned):
                        if prob > best_prob:
                            best_text, best_prob = cleaned, float(prob)

                while True:
                    try:
                        self.ocr_results.get_nowait()
                    except Empty:
                        break
                self.ocr_results.put_nowait(
                    (plate_crop, best_text, best_prob, vehicle_type)
                )
            except Exception as err:
                print(f"[ALPR OCR] Error: {err}")

    def set_source(self, mode: str, media_path: Optional[Path] = None) -> None:
        mode = mode.lower()
        if mode not in ("webcam", "media", "simulator"):
            raise ValueError(f"Unsupported source mode: {mode}")

        with self._lock:
            if self._cap is not None:
                self._cap.release()
                self._cap = None
            self._static_image = None
            self.latest_vehicle_boxes = []
            self.latest_plate_boxes = []
            self.latest_text = None
            self.source_mode = mode

            if mode == "webcam":
                self._cap = cv2.VideoCapture(0)
            elif mode == "media" and media_path is not None:
                self.media_path = media_path
                suffix = media_path.suffix.lower()
                if suffix in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
                    self.media_is_image = True
                    self._static_image = cv2.imread(str(media_path))
                else:
                    self.media_is_image = False
                    self._cap = cv2.VideoCapture(str(media_path))

        self._notify()

    def record_simulated_event(
        self,
        plate: str,
        vehicle_type: str,
        message: str,
        confidence: float = 0.98,
    ) -> None:
        formatted = format_indian_plate(plate)
        banner = self._render_plate_banner(formatted, vehicle_type)
        with self._lock:
            self.latest_detection = {
                "plate": plate.upper(),
                "formatted_plate": formatted,
                "confidence": round(confidence, 2),
                "vehicle_type": vehicle_type,
                "cropped_plate_b64": encode_image_b64(banner, max_width=320),
                "timestamp": time.strftime("%H:%M:%S"),
                "event_message": message,
            }
            if self.source_mode == "simulator":
                self.latest_jpeg = self._encode_placeholder(
                    f"SIMULATOR // {formatted}",
                    f"{vehicle_type.upper()} • {message}",
                    accent=(52, 211, 153),
                )
        self._notify()

    def _notify(self) -> None:
        if self.on_state_change:
            try:
                self.on_state_change()
            except Exception:
                pass

    def _render_plate_banner(self, formatted_plate: str, vehicle_type: str) -> np.ndarray:
        canvas = np.zeros((110, 380, 3), dtype=np.uint8)
        canvas[:] = (24, 24, 27)
        cv2.rectangle(canvas, (6, 6), (374, 104), (63, 63, 70), 2)
        cv2.rectangle(canvas, (14, 14), (48, 96), (37, 99, 235), -1)
        cv2.putText(
            canvas, "IND", (18, 62), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1
        )
        cv2.putText(
            canvas,
            formatted_plate,
            (64, 60),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.95,
            (244, 244, 245),
            2,
        )
        cv2.putText(
            canvas,
            f"CLASS: {vehicle_type.upper()}",
            (66, 88),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (161, 161, 170),
            1,
        )
        return canvas

    def _encode_placeholder(
        self,
        title: str,
        subtitle: str,
        accent: Tuple[int, int, int] = (113, 113, 122),
    ) -> bytes:
        frame = np.zeros((480, 854, 3), dtype=np.uint8)
        frame[:] = (12, 12, 14)
        cv2.rectangle(frame, (24, 24), (830, 456), (39, 39, 42), 1)
        cv2.circle(frame, (52, 54), 6, accent, -1)
        cv2.putText(
            frame, title, (72, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (244, 244, 245), 2
        )
        cv2.putText(
            frame, subtitle, (44, 245), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (161, 161, 170), 1
        )
        ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        return buf.tobytes() if ok else b""

    def _infer_vehicle_type(
        self, plate_box: Tuple[int, int, int, int]
    ) -> str:
        px1, py1, px2, py2 = plate_box
        pcx, pcy = (px1 + px2) / 2.0, (py1 + py2) / 2.0
        for label, vx1, vy1, vx2, vy2 in self.latest_vehicle_boxes:
            if vx1 <= pcx <= vx2 and vy1 <= pcy <= vy2:
                return label
        return "car"

    def _next_frame(self) -> Optional[np.ndarray]:
        with self._lock:
            mode = self.source_mode
            if mode == "simulator":
                return None
            if mode == "media":
                if self.media_is_image and self._static_image is not None:
                    return self._static_image.copy()
                if self._cap is not None:
                    ret, frame = self._cap.read()
                    if not ret:
                        self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        ret, frame = self._cap.read()
                    return frame if ret else None
                return None
            if mode == "webcam" and self._cap is not None:
                ret, frame = self._cap.read()
                return frame if ret else None
            return None

    def _run_loop(self) -> None:
        last_vehicle_time = 0.0
        last_plate_time = 0.0
        last_ocr_time = 0.0

        while not self._stop_event.is_set():
            frame = self._next_frame()
            if frame is None:
                if self.source_mode == "webcam":
                    self.latest_jpeg = self._encode_placeholder(
                        "WEBCAM UNAVAILABLE",
                        "No camera signal on device 0. Switch to Media or Simulator.",
                        accent=(248, 113, 113),
                    )
                time.sleep(0.08)
                continue

            now = time.monotonic()

            if now - last_vehicle_time >= self.VEHICLE_INTERVAL and self.vehicle_model:
                v_res = self.vehicle_model(frame, verbose=False)[0]
                v_boxes: List[Tuple[str, int, int, int, int]] = []
                for box in v_res.boxes:
                    cls_id = int(box.cls[0])
                    label = self.vehicle_model.names[cls_id]
                    if label in VEHICLE_CLASSES:
                        v_boxes.append((label, *map(int, box.xyxy[0])))
                self.latest_vehicle_boxes = v_boxes
                last_vehicle_time = now

            if now - last_plate_time >= self.PLATE_INTERVAL and self.plate_model:
                p_res = self.plate_model(frame, verbose=False)[0]
                candidates = [
                    (float(box.conf[0]), tuple(map(int, box.xyxy[0])))
                    for box in p_res.boxes
                ]
                candidates.sort(reverse=True, key=lambda c: c[0])
                self.latest_plate_boxes = [coords for _, coords in candidates]
                if not self.latest_plate_boxes:
                    self.latest_text = None
                last_plate_time = now

            for label, x1, y1, x2, y2 in self.latest_vehicle_boxes:
                cv2.rectangle(frame, (x1, y1), (x2, y2), (34, 197, 94), 2)
                cv2.putText(
                    frame,
                    label.upper(),
                    (x1, max(24, y1 - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.65,
                    (34, 197, 94),
                    2,
                )

            if self.latest_plate_boxes and now - last_ocr_time >= self.OCR_INTERVAL:
                x1, y1, x2, y2 = self.latest_plate_boxes[0]
                h, w = frame.shape[:2]
                x1, x2 = max(0, x1), min(w, x2)
                y1, y2 = max(0, y1), min(h, y2)
                plate_crop = frame[y1:y2, x1:x2].copy()
                if plate_crop.size:
                    v_type = self._infer_vehicle_type((x1, y1, x2, y2))
                    try:
                        self.ocr_jobs.put_nowait((plate_crop, v_type))
                        last_ocr_time = now
                    except Full:
                        pass

            for x1, y1, x2, y2 in self.latest_plate_boxes:
                cv2.rectangle(frame, (x1, y1), (x2, y2), (59, 130, 246), 2)
                if self.latest_text:
                    cv2.putText(
                        frame,
                        format_indian_plate(self.latest_text),
                        (x1, max(28, y1 - 10)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.8,
                        (250, 204, 21),
                        2,
                    )

            self._drain_ocr_results()

            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
            if ok:
                self.latest_jpeg = buf.tobytes()

            time.sleep(0.03)

    def _drain_ocr_results(self) -> None:
        try:
            while True:
                plate_crop, text, prob, vehicle_type = self.ocr_results.get_nowait()
                if not text:
                    continue

                self.latest_text = text
                self.plate_buffer[text] = self.plate_buffer.get(text, 0) + 1
                if self.plate_buffer[text] < self.FRAME_THRESHOLD:
                    continue

                current_time = time.time()
                if current_time - self.last_processed_time.get(text, 0.0) < self.COOLDOWN_SECONDS:
                    continue

                result = self.manager.handle_plate_scan(text, vehicle_type)
                self.last_processed_time[text] = current_time
                # Pop only the confirmed plate so other tracked plates retain their counts.
                self.plate_buffer.pop(text, None)

                with self._lock:
                    self.latest_detection = {
                        "plate": text,
                        "formatted_plate": format_indian_plate(text),
                        "confidence": round(prob, 2),
                        "vehicle_type": vehicle_type,
                        "cropped_plate_b64": encode_image_b64(plate_crop),
                        "timestamp": time.strftime("%H:%M:%S"),
                        "event_message": result["message"],
                    }
                self._notify()
        except Empty:
            pass

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "source_mode": self.source_mode,
                "media_filename": self.media_path.name if self.media_path else None,
                "latest_detection": dict(self.latest_detection),
            }

    def mjpeg_generator(self):
        while not self._stop_event.is_set():
            frame_bytes = self.latest_jpeg
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame_bytes + b"\r\n"
            )
            time.sleep(0.05)
