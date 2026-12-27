import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

from backend.db import ParkingDB, parse_time


class ParkingManager:
    """Thread-safe parking slot & barrier state manager hydrated from SQLite."""

    def __init__(self, db: ParkingDB) -> None:
        self.db = db
        self._lock = threading.RLock()
        self.total_slots: int = 12
        self.all_slots: List[str] = []
        self.available_slots: List[str] = []
        self.occupied_slots: Dict[str, Dict[str, Any]] = {}
        self.plate_to_slot: Dict[str, str] = {}
        self.barrier_state: str = "ENTRY READY"
        self._barrier_open_until: float = 0.0
        self.hydrate()

    def hydrate(self) -> None:
        """Load capacity & active (non-COMPLETED) sessions from SQLite on startup."""
        with self._lock:
            settings = self.db.get_settings()
            self.total_slots = max(1, int(settings["total_slots"]))
            self.all_slots = [f"S-{i:02d}" for i in range(1, self.total_slots + 1)]
            self.occupied_slots = {}
            self.plate_to_slot = {}

            active = self.db.get_active_sessions()
            for session in active:
                slot_id = session["slot_id"]
                plate = session["plate"].upper()
                self.occupied_slots[slot_id] = session
                self.plate_to_slot[plate] = slot_id
                if slot_id not in self.all_slots:
                    self.all_slots.append(slot_id)

            self.available_slots = [
                slot for slot in self.all_slots if slot not in self.occupied_slots
            ]
            self._recompute_barrier_state()

    def sync_from_db(self) -> bool:
        """Refresh active slots from DB and open barrier if an external payment completed."""
        with self._lock:
            prev_ids = {s["id"] for s in self.occupied_slots.values()}
            prev_pending = {
                s["id"]
                for s in self.occupied_slots.values()
                if s["status"] == "PENDING_PAYMENT"
            }
            active = self.db.get_active_sessions()
            new_ids = {s["id"] for s in active}

            # If a previously tracked session is no longer active (paid via Driver Portal),
            # open the exit barrier briefly.
            if prev_ids - new_ids:
                self._barrier_open_until = datetime.now().timestamp() + 4.0
                self.hydrate()
                return True

            new_pending = {
                s["id"] for s in active if s["status"] == "PENDING_PAYMENT"
            }
            if new_ids != prev_ids or new_pending != prev_pending:
                self.hydrate()
                return True
            return False

    def _recompute_barrier_state(self) -> None:
        has_pending = any(
            s["status"] == "PENDING_PAYMENT" for s in self.occupied_slots.values()
        )
        if has_pending:
            self.barrier_state = "EXIT LOCKED - AWAITING PAYMENT"
        elif datetime.now().timestamp() < self._barrier_open_until:
            self.barrier_state = "BARRIER OPEN"
        else:
            self.barrier_state = "ENTRY READY"

    def get_barrier_state(self) -> str:
        with self._lock:
            self._recompute_barrier_state()
            return self.barrier_state

    def handle_plate_scan(
        self, plate: str, vehicle_type: str = "car"
    ) -> Dict[str, Any]:
        """Handle an ALPR or simulator scan: assign entry slot or initiate two-step exit."""
        plate_norm = plate.strip().upper()
        with self._lock:
            existing = self.db.get_active_session_by_plate(plate_norm)
            if existing is None:
                if not self.available_slots:
                    return {
                        "action": "FULL",
                        "message": "Parking lot is at full capacity.",
                        "session": None,
                    }
                slot_id = self.available_slots.pop(0)
                session = self.db.create_session(plate_norm, vehicle_type, slot_id)
                self.occupied_slots[slot_id] = session
                self.plate_to_slot[plate_norm] = slot_id
                self._recompute_barrier_state()
                return {
                    "action": "ENTRY",
                    "message": f"{plate_norm} assigned to {slot_id}",
                    "session": session,
                }

            if existing["status"] == "PARKED":
                updated = self.db.initiate_exit(existing["id"])
                if updated:
                    self.occupied_slots[updated["slot_id"]] = updated
                    self._recompute_barrier_state()
                return {
                    "action": "EXIT_LOCKED",
                    "message": f"Exit bill generated for {plate_norm}. Awaiting payment.",
                    "session": updated,
                }

            # Already PENDING_PAYMENT -> keep barrier locked
            self._recompute_barrier_state()
            return {
                "action": "AWAITING_PAYMENT",
                "message": f"Payment pending for {plate_norm}. Barrier remains locked.",
                "session": existing,
            }

    def trigger_exit_by_session(self, session_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            session = self.db.get_session_by_id(session_id)
            if not session or session["status"] == "COMPLETED":
                return None
            updated = self.db.initiate_exit(session_id)
            if updated:
                self.occupied_slots[updated["slot_id"]] = updated
                self._recompute_barrier_state()
            return updated

    def confirm_payment(self, session_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            completed = self.db.complete_payment(session_id)
            if not completed:
                return None
            slot_id = completed["slot_id"]
            plate = completed["plate"].upper()
            self.occupied_slots.pop(slot_id, None)
            self.plate_to_slot.pop(plate, None)
            if slot_id in self.all_slots and slot_id not in self.available_slots:
                self.available_slots.append(slot_id)
                self.available_slots.sort(
                    key=lambda s: int(s.split("-")[1]) if "-" in s and s.split("-")[1].isdigit() else 999
                )
            self._barrier_open_until = datetime.now().timestamp() + 4.0
            self._recompute_barrier_state()
            return completed

    def fast_forward(self, session_id: int, minutes: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            updated = self.db.fast_forward_session(session_id, minutes)
            if updated:
                self.occupied_slots[updated["slot_id"]] = updated
            return updated

    def get_slots_snapshot(self) -> List[Dict[str, Any]]:
        with self._lock:
            settings = self.db.get_settings()
            now = datetime.now()
            snapshot: List[Dict[str, Any]] = []
            for slot_id in self.all_slots:
                session = self.occupied_slots.get(slot_id)
                if not session:
                    snapshot.append(
                        {
                            "slot_id": slot_id,
                            "occupied": False,
                            "session": None,
                            "elapsed_seconds": 0,
                            "running_amount": 0.0,
                        }
                    )
                else:
                    entry_dt = parse_time(session["entry_time"])
                    elapsed_seconds = max(0, int((now - entry_dt).total_seconds()))
                    if session["status"] == "PENDING_PAYMENT" and session["amount"] is not None:
                        running_amount = float(session["amount"])
                    else:
                        _, running_amount = self.db.calculate_fee(
                            session["entry_time"],
                            None,
                            session["vehicle_type"],
                            settings,
                        )
                    snapshot.append(
                        {
                            "slot_id": slot_id,
                            "occupied": True,
                            "session": session,
                            "elapsed_seconds": elapsed_seconds,
                            "running_amount": running_amount,
                        }
                    )
            return snapshot

    def get_pending_payments(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                s
                for s in self.occupied_slots.values()
                if s["status"] == "PENDING_PAYMENT"
            ]

    def get_kpis(self) -> Dict[str, Any]:
        with self._lock:
            occupied_count = len(self.occupied_slots)
            available_count = max(0, self.total_slots - occupied_count)
            return {
                "total_capacity": self.total_slots,
                "occupied_slots": occupied_count,
                "available_slots": available_count,
                "total_revenue": self.db.get_total_revenue(),
                "barrier_state": self.get_barrier_state(),
            }
