import asyncio
import csv
import io
import random
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import FastAPI, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.alpr_engine import ALPREngine, PLATE_PATTERN
from backend.db import ParkingDB
from backend.manager import ParkingManager

PROJECT_ROOT = Path(__file__).resolve().parents[1]
UPLOAD_DIR = PROJECT_ROOT / "data" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


class SourceRequest(BaseModel):
    mode: str = Field(..., pattern="^(webcam|media|simulator)$")


class SimEntryRequest(BaseModel):
    plate: Optional[str] = None
    vehicle_type: str = Field(default="car", pattern="^(car|motorcycle|truck|bus)$")


class SimExitRequest(BaseModel):
    plate: Optional[str] = None
    session_id: Optional[int] = None


class SimFastForwardRequest(BaseModel):
    session_id: int
    minutes: int = Field(..., ge=1, le=1440)


class SettingsUpdateRequest(BaseModel):
    total_slots: Optional[int] = Field(default=None, ge=1, le=100)
    rate_car: Optional[float] = Field(default=None, ge=1)
    rate_motorcycle: Optional[float] = Field(default=None, ge=1)
    rate_truck: Optional[float] = Field(default=None, ge=1)
    rate_bus: Optional[float] = Field(default=None, ge=1)
    min_charge: Optional[float] = Field(default=None, ge=0)


class ConnectionManager:
    def __init__(self) -> None:
        self.active: Set[WebSocket] = set()
        self.loop: Optional[asyncio.AbstractEventLoop] = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.active.discard(ws)

    async def broadcast_json(self, payload: Dict[str, Any]) -> None:
        dead: List[WebSocket] = []
        for ws in list(self.active):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.active.discard(ws)


def generate_random_indian_plate() -> str:
    states = ["UP", "DL", "MH", "KA", "TN", "HR", "GJ", "RJ"]
    st = random.choice(states)
    rto = f"{random.randint(10, 99):02d}"
    letters = "".join(random.choices("ABCDEFGHJKLMNPQRSTUVWXYZ", k=2))
    digits = f"{random.randint(1000, 9999):04d}"
    return f"{st}{rto}{letters}{digits}"


def build_state_payload(db: ParkingDB, manager: ParkingManager, engine: ALPREngine) -> Dict[str, Any]:
    return {
        "cloud_sync": db.is_cloud_enabled,
        "kpis": manager.get_kpis(),
        "slots": manager.get_slots_snapshot(),
        "pending_payments": manager.get_pending_payments(),
        "alpr": engine.get_snapshot(),
        "settings": db.get_settings(),
        "sessions": db.list_sessions(limit=100),
        "daily_revenue": db.get_daily_revenue(days=7),
    }


def create_app(
    db: Optional[ParkingDB] = None,
    start_engine: bool = True,
) -> FastAPI:
    parking_db = db or ParkingDB()
    manager = ParkingManager(parking_db)
    ws_manager = ConnectionManager()

    def trigger_broadcast() -> None:
        if ws_manager.loop and ws_manager.active:
            payload = build_state_payload(parking_db, manager, engine)
            asyncio.run_coroutine_threadsafe(
                ws_manager.broadcast_json(payload), ws_manager.loop
            )

    engine = ALPREngine(manager=manager, on_state_change=trigger_broadcast)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        ws_manager.set_loop(asyncio.get_running_loop())
        manager.hydrate()
        if start_engine:
            engine.start()

        sync_task: Optional[asyncio.Task] = None

        async def cloud_sync_loop() -> None:
            while True:
                await asyncio.sleep(2.0)
                try:
                    changed = await asyncio.to_thread(manager.sync_from_db)
                    if changed and ws_manager.active:
                        await ws_manager.broadcast_json(
                            build_state_payload(parking_db, manager, engine)
                        )
                except Exception:
                    pass

        if parking_db.is_cloud_enabled:
            sync_task = asyncio.create_task(cloud_sync_loop())

        try:
            yield
        finally:
            if sync_task:
                sync_task.cancel()
            if start_engine:
                engine.stop()

    app = FastAPI(title="AI Smart Parking ALPR Command Center", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.db = parking_db
    app.state.manager = manager
    app.state.engine = engine

    @app.get("/api/health")
    def health() -> Dict[str, Any]:
        return {"status": "ok", "barrier": manager.get_barrier_state()}

    @app.get("/api/state")
    def get_state() -> Dict[str, Any]:
        return build_state_payload(parking_db, manager, engine)

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await ws_manager.connect(ws)
        try:
            await ws.send_json(build_state_payload(parking_db, manager, engine))
            while True:
                try:
                    await asyncio.wait_for(ws.receive_text(), timeout=2.0)
                except asyncio.TimeoutError:
                    await ws.send_json(build_state_payload(parking_db, manager, engine))
        except WebSocketDisconnect:
            ws_manager.disconnect(ws)
        except Exception:
            ws_manager.disconnect(ws)

    @app.get("/api/video_feed")
    def video_feed():
        return StreamingResponse(
            engine.mjpeg_generator(),
            media_type="multipart/x-mixed-replace; boundary=frame",
        )

    @app.post("/api/source")
    def switch_source(req: SourceRequest) -> Dict[str, Any]:
        engine.set_source(req.mode)
        return {"source_mode": engine.source_mode}

    @app.post("/api/upload")
    async def upload_media(file: UploadFile = File(...)) -> Dict[str, Any]:
        filename = Path(file.filename or "upload.jpg").name
        suffix = Path(filename).suffix.lower()
        if suffix not in (".mp4", ".avi", ".mov", ".jpg", ".jpeg", ".png", ".webp"):
            raise HTTPException(
                status_code=400,
                detail="Unsupported file type. Upload .mp4, .jpg, or .png.",
            )
        dest = UPLOAD_DIR / filename
        content = await file.read()
        dest.write_bytes(content)
        engine.set_source("media", media_path=dest)
        return {"filename": filename, "source_mode": "media"}

    @app.post("/api/simulator/entry")
    def simulator_entry(req: SimEntryRequest) -> Dict[str, Any]:
        plate = (req.plate or generate_random_indian_plate()).strip().upper()
        plate = re.sub(r"[^A-Z0-9]", "", plate)
        if not re.match(PLATE_PATTERN, plate):
            raise HTTPException(
                status_code=400,
                detail="Invalid Indian plate format (expected e.g. UP16AB1234).",
            )
        result = manager.handle_plate_scan(plate, req.vehicle_type)
        engine.record_simulated_event(plate, req.vehicle_type, result["message"])
        return result

    @app.post("/api/simulator/exit")
    def simulator_exit(req: SimExitRequest) -> Dict[str, Any]:
        if req.session_id is not None:
            updated = manager.trigger_exit_by_session(req.session_id)
            if not updated:
                raise HTTPException(status_code=404, detail="Active session not found.")
            engine.record_simulated_event(
                updated["plate"],
                updated["vehicle_type"],
                f"Exit scan locked gate for {updated['plate']} (₹{updated['amount']})",
            )
            return {"action": "EXIT_LOCKED", "session": updated}

        if req.plate:
            plate = re.sub(r"[^A-Z0-9]", "", req.plate.strip().upper())
            existing = parking_db.get_active_session_by_plate(plate)
            if not existing:
                raise HTTPException(status_code=404, detail=f"No active session for {plate}.")
            updated = manager.trigger_exit_by_session(existing["id"])
            if updated:
                engine.record_simulated_event(
                    updated["plate"],
                    updated["vehicle_type"],
                    f"Exit scan locked gate for {updated['plate']} (₹{updated['amount']})",
                )
            return {"action": "EXIT_LOCKED", "session": updated}

        raise HTTPException(status_code=400, detail="Provide plate or session_id.")

    @app.post("/api/simulator/fast_forward")
    def simulator_fast_forward(req: SimFastForwardRequest) -> Dict[str, Any]:
        updated = manager.fast_forward(req.session_id, req.minutes)
        if not updated:
            raise HTTPException(status_code=404, detail="Parked session not found.")
        engine.record_simulated_event(
            updated["plate"],
            updated["vehicle_type"],
            f"Fast-forwarded {updated['plate']} by +{req.minutes} min",
        )
        return {"session": updated}

    @app.post("/api/sessions/{session_id}/exit")
    def exit_session(session_id: int) -> Dict[str, Any]:
        updated = manager.trigger_exit_by_session(session_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Active session not found.")
        engine.record_simulated_event(
            updated["plate"],
            updated["vehicle_type"],
            f"Exit scan locked gate for {updated['plate']} (₹{updated['amount']})",
        )
        return {"session": updated, "barrier_state": manager.get_barrier_state()}

    @app.post("/api/pay/{session_id}")
    def pay_session(session_id: int) -> Dict[str, Any]:
        completed = manager.confirm_payment(session_id)
        if not completed:
            raise HTTPException(status_code=404, detail="Session not found.")
        engine.record_simulated_event(
            completed["plate"],
            completed["vehicle_type"],
            f"Payment ₹{completed['amount']} confirmed. Gate open for {completed['plate']}.",
        )
        return {"session": completed, "barrier_state": manager.get_barrier_state()}

    @app.get("/api/sessions")
    def list_sessions(
        search: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        return parking_db.list_sessions(search=search, status=status, limit=limit)

    @app.get("/api/sessions/export")
    def export_sessions_csv():
        rows = parking_db.list_sessions(limit=5000)
        buf = io.StringIO()
        fieldnames = [
            "id",
            "plate",
            "vehicle_type",
            "slot_id",
            "entry_time",
            "exit_time",
            "duration_minutes",
            "amount",
            "status",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k) for k in fieldnames})
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=parking_sessions.csv"},
        )

    @app.get("/api/settings")
    def get_settings() -> Dict[str, Any]:
        return parking_db.get_settings()

    @app.put("/api/settings")
    def update_settings(req: SettingsUpdateRequest) -> Dict[str, Any]:
        updated = parking_db.update_settings(req.model_dump(exclude_none=True))
        manager.hydrate()
        trigger_broadcast()
        return updated

    if FRONTEND_DIST.exists():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            target = FRONTEND_DIST / full_path
            if full_path and target.is_file():
                return FileResponse(str(target))
            return FileResponse(str(FRONTEND_DIST / "index.html"))

    return app


app = create_app()
