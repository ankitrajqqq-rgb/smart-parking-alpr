# AI Smart Parking System (ALPR) — Command Center

An end-to-end **Automatic License Plate Recognition (ALPR)** and smart parking management system built around a custom-trained **YOLOv8** plate detection model (`models/best.pt`), **EasyOCR**, **FastAPI**, and a **React + Tailwind CSS** real-time command center.

---

## Features

- **Dual-Stage Computer Vision Pipeline:**
  - `yolov8n.pt` classifies incoming vehicle types (`car`, `motorcycle`, `truck`, `bus`) for tiered hourly billing.
  - `models/best.pt` localizes license plates, crops the highest-confidence detection, enhances contrast via **CLAHE + adaptive thresholding**, and validates Indian plate formats (`^[A-Z]{2}[0-9]{2}[A-Z]{1,2}[0-9]{3,4}$`) using an async **EasyOCR** worker queue.
- **Three Switchable Input Modes:**
  - **Live Webcam:** Real-time camera feed (`cv2.VideoCapture`) with multi-frame confirmation buffering.
  - **Media Upload:** Process pre-recorded gate videos (`.mp4`) or vehicle photos (`.jpg`, `.png`) directly through `models/best.pt`.
  - **Presentation Simulator:** Spawn virtual vehicles, fast-forward parking durations (`+30m`, `+1h`, `+3h`), and trigger exit scans on demand.
- **Automated Slot Allocation & State Recovery:**
  - Assigns the lowest-numbered available slot (`S-01`–`S-12`) on entry and hydrates active sessions from SQLite (`WAL` mode) on server restart.
- **Two-Step Exit Billing & UPI QR Payment Gate:**
  - Scanning an occupied vehicle at exit computes elapsed duration and tiered fees, locks the exit barrier (`EXIT LOCKED - AWAITING PAYMENT`), and generates an itemized invoice with a UPI QR code until payment is confirmed.

---

## Project Structure

```text
smart-parking-alpr/
├── backend/
│   ├── main.py          # FastAPI app, REST endpoints, WebSocket & MJPEG stream
│   ├── alpr_engine.py   # YOLOv8 + async EasyOCR pipeline & multi-source capture
│   ├── manager.py       # Slot allocation, startup hydration & barrier state machine
│   └── db.py            # Multi-session SQLite (WAL) schema & billing calculations
├── frontend/            # Vite + React + TypeScript + Tailwind CSS Command Center
├── models/
│   └── best.pt          # Custom-trained YOLOv8 license plate detection weights
├── tests/
│   └── test_parking_flow.py  # Pytest suite for multi-session & billing workflows
├── yolov8n.pt           # Pretrained YOLOv8 nano weights for vehicle classification
└── requirements.txt     # Python dependencies
```

---

## Quick Start

### 1. Backend Setup (Python 3.10+)

```powershell
# Create and activate virtual environment
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install Python dependencies
pip install -r requirements.txt
```

### 2. Build the Frontend (Optional if `frontend/dist` is already built)

```powershell
cd frontend
npm install
npm run build
cd ..
```

### 3. Run the Command Center

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open **`http://127.0.0.1:8000`** in your browser.

---

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

---

## Tech Stack

* **Computer Vision & OCR:** Ultralytics YOLOv8 (`best.pt`, `yolov8n.pt`), OpenCV, EasyOCR
* **Backend:** Python, FastAPI, Uvicorn, WebSockets, SQLite (WAL mode)
* **Frontend:** React, TypeScript, Vite, Tailwind CSS, Lucide Icons
