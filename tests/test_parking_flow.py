from datetime import datetime, timedelta
from fastapi.testclient import TestClient

from backend.db import ParkingDB, format_now
from backend.main import create_app
from backend.manager import ParkingManager


def test_multi_session_reentry_same_plate():
    """Verify the same license plate can park, exit, pay, and re-enter in a new session."""
    db = ParkingDB(":memory:")
    manager = ParkingManager(db)

    first_entry = manager.handle_plate_scan("UP16AB1234", "car")
    assert first_entry["action"] == "ENTRY"
    s1 = first_entry["session"]
    assert s1["slot_id"] == "S-01"
    assert s1["status"] == "PARKED"

    # Exit & pay first session
    first_exit = manager.handle_plate_scan("UP16AB1234", "car")
    assert first_exit["action"] == "EXIT_LOCKED"
    assert first_exit["session"]["status"] == "PENDING_PAYMENT"

    completed = manager.confirm_payment(s1["id"])
    assert completed is not None
    assert completed["status"] == "COMPLETED"

    # Re-enter with the same plate -> must create a second distinct session row
    second_entry = manager.handle_plate_scan("UP16AB1234", "car")
    assert second_entry["action"] == "ENTRY"
    s2 = second_entry["session"]
    assert s2["id"] != s1["id"]
    assert s2["slot_id"] == "S-01"
    assert s2["status"] == "PARKED"

    all_sessions = db.list_sessions()
    assert len(all_sessions) == 2


def test_server_restart_slot_hydration():
    """Verify ParkingManager restores PARKED & PENDING_PAYMENT slots from DB on restart."""
    db = ParkingDB(":memory:")
    # Seed DB directly as if written by a previous server process
    s1 = db.create_session("DL01CD5678", "car", "S-01")
    s2 = db.create_session("MH12EF9012", "truck", "S-03")
    db.initiate_exit(s2["id"])
    s3 = db.create_session("KA05GH3456", "motorcycle", "S-02")
    db.complete_payment(s3["id"])

    # Simulate fresh server startup
    hydrated_manager = ParkingManager(db)
    assert "S-01" in hydrated_manager.occupied_slots
    assert "S-03" in hydrated_manager.occupied_slots
    assert "S-02" not in hydrated_manager.occupied_slots
    assert "S-02" in hydrated_manager.available_slots
    assert hydrated_manager.get_barrier_state() == "EXIT LOCKED - AWAITING PAYMENT"

    # New vehicle should get lowest free slot (S-02)
    res = hydrated_manager.handle_plate_scan("RJ14XY9999", "car")
    assert res["session"]["slot_id"] == "S-02"
    assert res["session"]["id"] != s1["id"]


def test_two_step_exit_billing_lock_and_unlock():
    """Verify two-step exit locks barrier with tiered fee and /api/pay/{id} unlocks & frees slot."""
    db = ParkingDB(":memory:")
    app = create_app(db=db, start_engine=False)
    client = TestClient(app)

    # Seed a truck parked 2 hours ago (rate_truck = 40/hr -> ₹80)
    two_hours_ago = format_now(datetime.now() - timedelta(hours=2))
    session = db.create_session("HR26DK8337", "truck", "S-01", entry_time=two_hours_ago)
    app.state.manager.hydrate()

    # Step 1: Exit scan transitions to PENDING_PAYMENT & locks barrier
    exit_resp = client.post(f"/api/sessions/{session['id']}/exit")
    assert exit_resp.status_code == 200
    exit_data = exit_resp.json()
    assert exit_data["session"]["status"] == "PENDING_PAYMENT"
    assert exit_data["session"]["amount"] >= 79.0
    assert exit_data["barrier_state"] == "EXIT LOCKED - AWAITING PAYMENT"

    # Step 2: /api/pay/{session_id} marks COMPLETED, frees slot, and opens barrier
    pay_resp = client.post(f"/api/pay/{session['id']}")
    assert pay_resp.status_code == 200
    pay_data = pay_resp.json()
    assert pay_data["session"]["status"] == "COMPLETED"
    assert pay_data["barrier_state"] == "BARRIER OPEN"

    state_resp = client.get("/api/state").json()
    assert state_resp["kpis"]["occupied_slots"] == 0
    assert state_resp["kpis"]["available_slots"] == 12
    assert state_resp["kpis"]["total_revenue"] == pay_data["session"]["amount"]
