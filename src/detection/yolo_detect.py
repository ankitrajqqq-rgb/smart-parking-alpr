from ultralytics import YOLO
import cv2
import easyocr
import numpy as np
import re
import time
from queue import Empty, Full, Queue
from threading import Thread

# 🔥 UPDATED IMPORT (IMPORTANT)
from src.database.db import vehicle_entry, vehicle_exit
from src.parking.manager import ParkingManager

# 🔥 USER INPUT
total_slots = int(input("Enter total parking slots: "))
manager = ParkingManager(total_slots)

# 🔥 LOAD MODELS
vehicle_model = YOLO("yolov8n.pt")
plate_model = YOLO("models/best.pt")

reader = easyocr.Reader(['en'], gpu=False)

vehicle_classes = ["car", "motorcycle", "bus", "truck"]

cap = cv2.VideoCapture(0)

# 🔥 SYSTEM VARIABLES
plate_buffer = {}
FRAME_THRESHOLD = 3
last_processed_time = {}
COOLDOWN = 5

# The camera is displayed continuously.  Inference is deliberately paced so
# one slow OCR call cannot make the UI fall behind the live feed.
VEHICLE_INTERVAL = 0.25
PLATE_INTERVAL = 0.12
OCR_INTERVAL = 0.35

ocr_jobs = Queue(maxsize=1)
ocr_results = Queue(maxsize=1)

plate_pattern = r'^[A-Z]{2}[0-9]{2}[A-Z]{1,2}[0-9]{3,4}$'


def preprocess_plate(plate_crop):
    gray = cv2.cvtColor(plate_crop, cv2.COLOR_BGR2GRAY)
    gray = cv2.bilateralFilter(gray, 11, 17, 17)
    _, thresh = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY)
    return cv2.resize(thresh, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)


def ocr_worker():
    """Run the expensive preprocessing and EasyOCR work off the UI thread."""
    while True:
        plate_crop = ocr_jobs.get()
        if plate_crop is None:
            return

        try:
            thresh = preprocess_plate(plate_crop)
            candidates = reader.readtext(thresh)
            best_text = None
            best_probability = 0.0

            for _, text, probability in candidates:
                text = re.sub(r'[^A-Z0-9]', '', text.strip().upper())
                if probability >= 0.5 and re.match(plate_pattern, text):
                    if probability > best_probability:
                        best_text, best_probability = text, probability

            # Keep only the newest result. A stale preview is never queued.
            while True:
                try:
                    ocr_results.get_nowait()
                except Empty:
                    break
            ocr_results.put_nowait((thresh, best_text))
        except Exception as error:
            print(f"OCR failed: {error}")


Thread(target=ocr_worker, daemon=True).start()

last_vehicle_time = 0.0
last_plate_time = 0.0
last_ocr_time = 0.0
latest_plate_boxes = []
latest_vehicle_boxes = []
latest_processed_plate = None
latest_text = None
no_plate_preview = np.zeros((120, 500), dtype=np.uint8)
cv2.putText(no_plate_preview, "Waiting for a plate...", (35, 70),
            cv2.FONT_HERSHEY_SIMPLEX, 0.8, 255, 2)

try:
    while True:
        ret, frame = cap.read()

        if not ret:
            print("Failed to grab frame")
            break

        now = time.monotonic()

        # Vehicle boxes are only visual context, so running this model four
        # times per second is sufficient and avoids duplicating work.
        if now - last_vehicle_time >= VEHICLE_INTERVAL:
            vehicle_results = vehicle_model(frame, verbose=False)[0]
            latest_vehicle_boxes = []
            for box in vehicle_results.boxes:
                class_id = int(box.cls[0])
                label = vehicle_model.names[class_id]
                if label in vehicle_classes:
                    latest_vehicle_boxes.append((label, *map(int, box.xyxy[0])))
            last_vehicle_time = now

        # Plates drive the ALPR logic. This model is still responsive, but is
        # no longer called for every camera frame.
        if now - last_plate_time >= PLATE_INTERVAL:
            plate_results = plate_model(frame, verbose=False)[0]
            plate_candidates = [
                (float(box.conf[0]), tuple(map(int, box.xyxy[0])))
                for box in plate_results.boxes
            ]
            plate_candidates.sort(reverse=True, key=lambda candidate: candidate[0])
            latest_plate_boxes = [coordinates for _, coordinates in plate_candidates]
            if not latest_plate_boxes:
                latest_text = None
            last_plate_time = now

        for label, x1, y1, x2, y2 in latest_vehicle_boxes:
            cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
            cv2.putText(frame, label, (x1, y1 - 10),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)

        # OCR only the most confident plate; this keeps a person/other object
        # from becoming the processed-plate preview when several boxes exist.
        if latest_plate_boxes and now - last_ocr_time >= OCR_INTERVAL:
            x1, y1, x2, y2 = latest_plate_boxes[0]
            height, width = frame.shape[:2]
            x1, x2 = max(0, x1), min(width, x2)
            y1, y2 = max(0, y1), min(height, y2)
            plate_crop = frame[y1:y2, x1:x2].copy()

            if plate_crop.size:
                try:
                    ocr_jobs.put_nowait(plate_crop)
                    last_ocr_time = now
                except Full:
                    pass  # The worker is busy; keep the UI responsive.

        for x1, y1, x2, y2 in latest_plate_boxes:
            cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 0, 255), 2)
            if latest_text:
                cv2.putText(frame, latest_text, (x1, max(30, y1 - 10)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)

        # Apply OCR results and parking changes in the main thread. Database
        # calls are now event-driven, not performed for every video frame.
        try:
            while True:
                latest_processed_plate, text = ocr_results.get_nowait()
                if not text:
                    continue

                latest_text = text
                plate_buffer[text] = plate_buffer.get(text, 0) + 1
                if plate_buffer[text] < FRAME_THRESHOLD:
                    continue

                current_time = time.time()
                if current_time - last_processed_time.get(text, 0) < COOLDOWN:
                    continue

                print("\n✅ FINAL Plate Detected:", text)
                if text not in manager.occupied:
                    slot = manager.assign_slot(text)
                    if slot is None:
                        print("❌ Parking Full!")
                    else:
                        vehicle_entry(text, slot)
                        print(f"✅ Assigned Slot: {slot}")
                else:
                    allowed = vehicle_exit(text)
                    if not allowed:
                        print("💳 Waiting for dashboard payment...")
                    else:
                        slot = manager.release_slot(text)
                        print(f"🚪 Freed Slot: {slot}")

                last_processed_time[text] = current_time
                plate_buffer.clear()
        except Empty:
            pass

        if latest_processed_plate is not None and latest_plate_boxes:
            cv2.imshow("Processed Plate", latest_processed_plate)
        else:
            # Never leave the previous vehicle's crop on screen after it has
            # left the detector's view.
            cv2.imshow("Processed Plate", no_plate_preview)

        cv2.imshow("Smart Parking System", frame)

        if cv2.waitKey(1) & 0xFF == ord('q'):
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
