from datetime import datetime, timedelta
from types import SimpleNamespace
from fastapi.testclient import TestClient

from backend.db import ParkingDB, format_now
from backend.main import create_app
from backend.manager import ParkingManager


class FakeSupabaseQuery:
    def __init__(self, store, table_name: str, fail: bool = False) -> None:
        self.store = store
        self.table_name = table_name
        self.fail = fail
        self._op = "select"
        self._payload = None
        self._filters = []
        self._limit = None
        self._desc = False

    def select(self, *_args):
        self._op = "select"
        return self

    def insert(self, payload):
        self._op = "insert"
        self._payload = payload
        return self

    def update(self, payload):
        self._op = "update"
        self._payload = payload
        return self

    def upsert(self, payload):
        self._op = "upsert"
        self._payload = payload
        return self

    def eq(self, col, val):
        self._filters.append(("eq", col, val))
        return self

    def neq(self, col, val):
        self._filters.append(("neq", col, val))
        return self

    def order(self, col, desc=False):
        self._order_col = col
        self._desc = desc
        return self

    def limit(self, count: int):
        self._limit = count
        return self

    def _matches(self, row) -> bool:
        for op, col, val in self._filters:
            if op == "eq" and row.get(col) != val:
                return False
            if op == "neq" and row.get(col) == val:
                return False
        return True

    def execute(self):
        if self.fail:
            raise RuntimeError("Simulated Supabase network failure")
        rows = self.store[self.table_name]
        if self._op == "insert":
            new_row = dict(self._payload)
            new_row["id"] = len(rows) + 1
            rows.append(new_row)
            return SimpleNamespace(data=[dict(new_row)])
        if self._op == "update":
            updated = []
            for r in rows:
                if self._matches(r):
                    r.update(self._payload)
                    updated.append(dict(r))
            return SimpleNamespace(data=updated)
        if self._op == "upsert":
            for item in self._payload:
                existing = next((r for r in rows if r["key"] == item["key"]), None)
                if existing:
                    existing.update(item)
                else:
                    rows.append(dict(item))
            return SimpleNamespace(data=list(self._payload))

        matched = [dict(r) for r in rows if self._matches(r)]
        if hasattr(self, "_order_col"):
            matched.sort(key=lambda r: r.get(self._order_col, 0), reverse=self._desc)
        if self._limit is not None:
            matched = matched[: self._limit]
        return SimpleNamespace(data=matched)


class FakeSupabaseClient:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.store = {
            "parking_sessions": [],
            "parking_settings": [
                {"key": "total_slots", "value": "12"},
                {"key": "rate_car", "value": "20"},
                {"key": "rate_motorcycle", "value": "10"},
                {"key": "rate_truck", "value": "40"},
                {"key": "rate_bus", "value": "40"},
                {"key": "min_charge", "value": "10"},
            ],
        }

    def table(self, name: str) -> FakeSupabaseQuery:
        return FakeSupabaseQuery(self.store, name, fail=self.fail)


def test_multi_session_reentry_same_plate():
    """Verify the same license plate can park, exit, pay, and re-enter in a new session."""
    db = ParkingDB(":memory:", use_env_supabase=False)
    manager = ParkingManager(db)

    first_entry = manager.handle_plate_scan("UP16AB1234", "car")
    assert first_entry["action"] == "ENTRY"
    s1 = first_entry["session"]
    assert s1["slot_id"] == "S-01"
    assert s1["status"] == "PARKED"

    first_exit = manager.handle_plate_scan("UP16AB1234", "car")
    assert first_exit["action"] == "EXIT_LOCKED"
    assert first_exit["session"]["status"] == "PENDING_PAYMENT"

    completed = manager.confirm_payment(s1["id"])
    assert completed is not None
    assert completed["status"] == "COMPLETED"

    second_entry = manager.handle_plate_scan("UP16AB1234", "car")
    assert second_entry["action"] == "ENTRY"
    s2 = second_entry["session"]
    assert s2["id"] != s1["id"]
    assert s2["slot_id"] == "S-01"
    assert s2["status"] == "PARKED"

    assert len(db.list_sessions()) == 2


def test_server_restart_slot_hydration():
    """Verify ParkingManager restores PARKED & PENDING_PAYMENT slots from DB on restart."""
    db = ParkingDB(":memory:", use_env_supabase=False)
    s1 = db.create_session("DL01CD5678", "car", "S-01")
    s2 = db.create_session("MH12EF9012", "truck", "S-03")
    db.initiate_exit(s2["id"])
    s3 = db.create_session("KA05GH3456", "motorcycle", "S-02")
    db.complete_payment(s3["id"])

    hydrated_manager = ParkingManager(db)
    assert "S-01" in hydrated_manager.occupied_slots
    assert "S-03" in hydrated_manager.occupied_slots
    assert "S-02" not in hydrated_manager.occupied_slots
    assert "S-02" in hydrated_manager.available_slots
    assert hydrated_manager.get_barrier_state() == "EXIT LOCKED - AWAITING PAYMENT"

    res = hydrated_manager.handle_plate_scan("RJ14XY9999", "car")
    assert res["session"]["slot_id"] == "S-02"
    assert res["session"]["id"] != s1["id"]


def test_two_step_exit_billing_lock_and_unlock():
    """Verify two-step exit locks barrier with tiered fee and /api/pay/{id} unlocks & frees slot."""
    db = ParkingDB(":memory:", use_env_supabase=False)
    app = create_app(db=db, start_engine=False)
    client = TestClient(app)

    two_hours_ago = format_now(datetime.now() - timedelta(hours=2))
    session = db.create_session("HR26DK8337", "truck", "S-01", entry_time=two_hours_ago)
    app.state.manager.hydrate()

    exit_resp = client.post(f"/api/sessions/{session['id']}/exit")
    assert exit_resp.status_code == 200
    exit_data = exit_resp.json()
    assert exit_data["session"]["status"] == "PENDING_PAYMENT"
    assert exit_data["session"]["amount"] >= 79.0
    assert exit_data["barrier_state"] == "EXIT LOCKED - AWAITING PAYMENT"

    pay_resp = client.post(f"/api/pay/{session['id']}")
    assert pay_resp.status_code == 200
    pay_data = pay_resp.json()
    assert pay_data["session"]["status"] == "COMPLETED"
    assert pay_data["barrier_state"] == "BARRIER OPEN"

    state_resp = client.get("/api/state").json()
    assert state_resp["kpis"]["occupied_slots"] == 0
    assert state_resp["kpis"]["available_slots"] == 12
    assert state_resp["kpis"]["total_revenue"] == pay_data["session"]["amount"]


def test_supabase_sync_and_offline_sqlite_fallback():
    """Verify Supabase repository syncs sessions and falls back to SQLite when unreachable."""
    fake_sb = FakeSupabaseClient()
    db = ParkingDB(":memory:", supabase_client=fake_sb)
    manager = ParkingManager(db)

    entry = manager.handle_plate_scan("UP16ZZ0001", "car")
    assert entry["action"] == "ENTRY"
    assert len(fake_sb.store["parking_sessions"]) == 1
    assert fake_sb.store["parking_sessions"][0]["plate"] == "UP16ZZ0001"

    # Simulate external payment via Driver Portal directly in Supabase
    fake_sb.store["parking_sessions"][0]["status"] = "COMPLETED"
    fake_sb.store["parking_sessions"][0]["amount"] = 20.0
    changed = manager.sync_from_db()
    assert changed is True
    assert manager.get_barrier_state() == "BARRIER OPEN"
    assert "S-01" in manager.available_slots

    # Simulate Supabase network outage -> must seamlessly fall back to local SQLite
    fake_sb.fail = True
    fallback_session = db.create_session("DL02AA1111", "car", "S-02")
    assert fallback_session["plate"] == "DL02AA1111"
    assert len(db.get_active_sessions()) == 1
