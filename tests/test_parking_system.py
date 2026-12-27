from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest

import src.database.db as db
import src.detection.yolo_detect as yd
from src.parking.manager import ParkingManager


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate SQLite DB and captures directory for each test."""
    test_db = tmp_path / "test_parking.db"
    test_captures = (tmp_path / "captures").resolve()
    monkeypatch.setattr(db, "DATABASE_PATH", test_db)
    monkeypatch.setattr(yd, "CAPTURES_DIR", test_captures)
    db.init_db()
    return tmp_path


# ---------------------------------------------------------------------------
# 1. ParkingManager tests
# ---------------------------------------------------------------------------
def test_parking_manager_allocation_release_and_full() -> None:
    mgr = ParkingManager(3)
    assert mgr.assign_slot("MH12DE1433") == 1
    assert mgr.assign_slot("MH12DE1433") == 1  # idempotent for already parked
    assert mgr.assign_slot("DL01AB1234") == 2
    assert mgr.assign_slot("KA05MN9999") == 3
    assert mgr.assign_slot("GJ01XY0001") is None  # lot full

    assert mgr.release_slot("MH12DE1433") == 1
    assert mgr.available_slots == [1]
    assert mgr.assign_slot("GJ01XY0001") == 1
    assert mgr.get_status() == {"total": 3, "available": 0, "occupied": 3}


def test_parking_manager_bounds_and_sync() -> None:
    with pytest.raises(ValueError):
        ParkingManager(0)
    with pytest.raises(ValueError):
        ParkingManager(501)

    mgr = ParkingManager(4)
    mgr.sync_from_db([
        ("MH12DE1433", 2),
        ("DL01AB1234", 2),   # duplicate slot ignored
        ("KA05MN9999", 99),  # out-of-range slot ignored
    ])
    assert mgr.occupied == {"MH12DE1433": 2}
    assert mgr.available_slots == [1, 3, 4]


# ---------------------------------------------------------------------------
# 2. Database lifecycle, schema migration & billing tests
# ---------------------------------------------------------------------------
def test_legacy_schema_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    legacy_db = tmp_path / "legacy.db"
    with sqlite3.connect(legacy_db) as conn:
        conn.execute("""
            CREATE TABLE parking (
                plate TEXT PRIMARY KEY,
                slot INTEGER,
                entry_time TEXT,
                exit_time TEXT,
                amount REAL,
                paid INTEGER DEFAULT 0
            )
        """)
        conn.execute(
            "INSERT INTO parking VALUES ('MH12DE1433', 1, '2026-12-26 10:00:00', NULL, NULL, 0)"
        )
        conn.commit()

    monkeypatch.setattr(db, "DATABASE_PATH", legacy_db)
    db.init_db()

    with db.get_connection() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(parking)").fetchall()}
        for expected in ("id", "entry_image", "exit_image", "entry_conf", "exit_conf", "duration_minutes"):
            assert expected in cols
        row = conn.execute("SELECT * FROM parking WHERE plate = 'MH12DE1433'").fetchone()
        assert row["id"] == 1
        assert row["slot"] == 1


def test_session_schema_removes_plate_primary_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_db = tmp_path / "session_legacy.db"
    with sqlite3.connect(session_db) as conn:
        conn.execute("""
            CREATE TABLE parking (
                id INTEGER UNIQUE,
                plate TEXT PRIMARY KEY,
                slot INTEGER,
                entry_time TEXT,
                exit_time TEXT,
                duration_minutes REAL,
                amount REAL,
                paid INTEGER DEFAULT 0
            )
        """)
        conn.execute(
            "INSERT INTO parking (plate, slot, entry_time, exit_time, paid) "
            "VALUES ('MH12DE1433', 1, '2026-12-26T10:00:00', "
            "'2026-12-26T10:01:00', 1)"
        )
        conn.commit()

    monkeypatch.setattr(db, "DATABASE_PATH", session_db)
    db.init_db()
    session = db.vehicle_entry("MH12DE1433", 1)

    assert session is not None
    with db.get_connection() as conn:
        table_info = conn.execute("PRAGMA table_info(parking)").fetchall()
        plate_column = next(row for row in table_info if row["name"] == "plate")
        assert plate_column["pk"] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM parking WHERE plate = 'MH12DE1433'"
        ).fetchone()[0] == 2


def test_lifecycle_preserves_existing_required_session_columns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    compatible_db = tmp_path / "compatible.db"
    with sqlite3.connect(compatible_db) as conn:
        conn.execute("""
            CREATE TABLE parking (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plate TEXT NOT NULL,
                vehicle_type TEXT NOT NULL DEFAULT 'car',
                slot_id TEXT NOT NULL,
                slot INTEGER,
                entry_time TEXT NOT NULL,
                exit_time TEXT,
                duration_minutes INTEGER,
                amount REAL,
                status TEXT NOT NULL DEFAULT 'PARKED',
                paid INTEGER DEFAULT 0
            )
        """)
        conn.commit()

    monkeypatch.setattr(db, "DATABASE_PATH", compatible_db)
    db.init_db()
    session = db.vehicle_entry("MH12DE1433", 2)

    assert session is not None
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT vehicle_type, slot_id, status FROM parking WHERE id = ?",
            (session["id"],),
        ).fetchone()
        assert tuple(row) == ("car", "S-02", "PARKED")

    exit_result = db.vehicle_exit("MH12DE1433")
    assert exit_result["status"] == "BILLED"
    with db.get_connection() as conn:
        assert conn.execute(
            "SELECT status FROM parking WHERE id = ?", (session["id"],)
        ).fetchone()["status"] == "PENDING_PAYMENT"

    assert db.make_payment(session["id"])
    with db.get_connection() as conn:
        assert conn.execute(
            "SELECT status FROM parking WHERE id = ?", (session["id"],)
        ).fetchone()["status"] == "COMPLETED"


def test_db_lifecycle_billing_and_reentry(isolated_env: Path) -> None:
    # Billing precision
    dur_short, amt_short = db.calculate_bill("2026-12-26T10:00:00", "2026-12-26T10:00:15")
    assert dur_short == "0h 0m 15s"
    assert amt_short == db.MIN_BASE_FEE

    dur_2h, amt_2h = db.calculate_bill("2026-12-26T10:00:00", "2026-12-26T12:00:00")
    assert dur_2h == "2h 0m 0s"
    assert amt_2h == 40.0

    # Entry & duplicate guard
    s1 = db.vehicle_entry("MH12DE1433", 1, entry_image="captures/e1.jpg", entry_conf=0.92)
    assert s1 is not None and s1["id"] == 1
    assert db.vehicle_entry("MH12DE1433", 2) is None

    # Exit -> Bill generated, gate blocked
    res_exit = db.vehicle_exit("MH12DE1433", exit_image="captures/x1.jpg", exit_conf=0.88)
    assert res_exit["status"] == "BILLED"
    assert res_exit["allowed"] is False
    assert res_exit["amount"] >= db.MIN_BASE_FEE

    # Unpaid re-scan -> blocked
    res_blocked = db.vehicle_exit("MH12DE1433")
    assert res_blocked["status"] == "BLOCKED"
    assert res_blocked["allowed"] is False

    # Pay -> allowed
    assert db.make_payment(s1["id"]) is True
    res_allowed = db.vehicle_exit("MH12DE1433")
    assert res_allowed["status"] == "ALLOWED"
    assert res_allowed["allowed"] is True

    # Returning vehicle starts session #2 cleanly
    s2 = db.vehicle_entry("MH12DE1433", 1)
    assert s2 is not None and s2["id"] == 2


def test_detector_state_machine_end_to_end(isolated_env: Path) -> None:
    mgr = ParkingManager(3)
    last_time: dict[str, float] = {}
    ack_paid: set[int] = set()
    crop = np.full((40, 120, 3), 200, dtype=np.uint8)

    # Scan 1: Entry
    b1, _, st1 = yd.process_confirmed_plate(
        "MH12DE1433", mgr, last_time, ack_paid,
        plate_crop=crop, confidence=0.94, now=100.0, enable_audio=False,
    )
    assert "ENTRY GRANTED" in b1 and st1 == "OPEN"
    assert mgr.occupied == {"MH12DE1433": 1}

    # Debounce inside cooldown
    assert yd.process_confirmed_plate(
        "MH12DE1433", mgr, last_time, ack_paid, now=104.0, enable_audio=False
    ) is None

    # Scan 2: Exit billed
    b2, _, st2 = yd.process_confirmed_plate(
        "MH12DE1433", mgr, last_time, ack_paid,
        plate_crop=crop, confidence=0.90, now=100.0 + yd.COOLDOWN + 1, enable_audio=False,
    )
    assert "EXIT BILLED" in b2 and st2 == "CLOSED"
    assert mgr.occupied == {}

    # Scan 3: Blocked until paid
    b3, _, st3 = yd.process_confirmed_plate(
        "MH12DE1433", mgr, last_time, ack_paid,
        now=100.0 + 2 * yd.COOLDOWN + 2, enable_audio=False,
    )
    assert "EXIT BLOCKED" in b3 and st3 == "CLOSED"

    # Pay & Scan -> Verified
    latest = db.get_latest_session("MH12DE1433")
    assert latest is not None and db.make_payment(latest["id"]) is True
    b4, _, st4 = yd.process_confirmed_plate(
        "MH12DE1433", mgr, last_time, ack_paid,
        now=100.0 + 3 * yd.COOLDOWN + 3, enable_audio=False,
    )
    assert "PAYMENT VERIFIED" in b4 and st4 == "OPEN"

    # Subsequent scan after cooldown -> Fresh session #2
    b5, _, st5 = yd.process_confirmed_plate(
        "MH12DE1433", mgr, last_time, ack_paid,
        now=100.0 + 4 * yd.COOLDOWN + 4, enable_audio=False,
    )
    assert "ENTRY GRANTED" in b5 and st5 == "OPEN"
    assert db.get_latest_session("MH12DE1433")["id"] == 2


# ---------------------------------------------------------------------------
# 3. OCR, Voting & Security Sanitization tests
# ---------------------------------------------------------------------------
def test_plate_validation_and_disambiguation() -> None:
    assert yd.correct_indian_plate("MH12DE1433") == "MH12DE1433"
    assert yd.correct_indian_plate("MH12DE143") is None
    assert yd.correct_indian_plate("MHIZDEI433") == "MH12DE1433"
    assert yd.correct_indian_plate("0L01AB1234") == "OL01AB1234"
    assert yd.correct_indian_plate("INVALID12") is None

    with pytest.raises(ValueError):
        db.validate_plate("<script>alert(1)</script>")
    with pytest.raises(ValueError):
        db.validate_slot(0)
    with pytest.raises(ValueError):
        db.validate_confidence(1.5)


def test_rolling_plate_voter() -> None:
    voter = yd.RollingPlateVoter()
    assert voter.add_and_decide("MH12DE1433", 0.90, now=1.0) is None
    assert voter.add_and_decide("MH12DE1432", 0.55, now=1.2) is None
    assert voter.add_and_decide("MH12DE1433", 0.92, now=1.4) is None
    assert voter.add_and_decide("MH12DE1433", 0.91, now=2.3) == "MH12DE1433"
    assert voter.last_winning_conf == pytest.approx(0.91, abs=1e-4)


def test_rolling_plate_voter_rejects_incomplete_plates() -> None:
    voter = yd.RollingPlateVoter()
    assert voter.add_and_decide("MH12DE143", 0.99, now=1.0) is None
    assert voter.candidates == {}


def test_rolling_plate_voter_keeps_candidates_independent() -> None:
    voter = yd.RollingPlateVoter()
    assert voter.add_and_decide("MH12DE1433", 0.95, now=1.0) is None
    assert voter.add_and_decide("DL01AB1234", 0.60, now=1.1) is None
    assert voter.add_and_decide("DL01AB1234", 0.60, now=1.5) is None
    assert voter.add_and_decide("DL01AB1234", 0.60, now=2.4) == "DL01AB1234"
    assert "MH12DE1433" in voter.candidates


def test_vehicle_entry_serializes_active_session_guard(isolated_env: Path) -> None:
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(
            lambda slot: db.vehicle_entry("MH12DE1433", slot),
            (1, 2),
        ))

    assert sum(result is not None for result in results) == 1
    assert db.get_active_session("MH12DE1433") is not None
    with db.get_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM parking "
            "WHERE plate = 'MH12DE1433' AND exit_time IS NULL"
        ).fetchone()[0] == 1


def test_path_traversal_and_xss_sanitization(isolated_env: Path) -> None:
    crop = np.full((30, 90, 3), 180, dtype=np.uint8)
    rel = yd.save_plate_capture(crop, "../../entry", "../MH12DE1433;rm -rf")
    assert rel is not None
    saved = (isolated_env / rel).resolve()
    assert saved.is_relative_to(yd.CAPTURES_DIR)
    assert saved.exists()

    import html
    malicious = "<img src=x onerror=alert(1)>"
    escaped = html.escape(malicious, quote=True)
    assert "<" not in escaped and ">" not in escaped


# ---------------------------------------------------------------------------
# 4. Concurrent SQLite WAL Read/Write Stress Test
# ---------------------------------------------------------------------------
def test_concurrent_wal_reads_and_writes(isolated_env: Path) -> None:
    plates = [f"MH12AB{1000 + i}" for i in range(20)]

    def writer(idx: int) -> None:
        plate = plates[idx]
        slot = (idx % 10) + 1
        session = db.vehicle_entry(plate, slot)
        assert session is not None
        db.vehicle_exit(plate)
        db.make_payment(session["id"])

    def reader(_: int) -> int:
        with db.get_connection() as conn:
            rows = conn.execute("SELECT COUNT(*) FROM parking").fetchone()[0]
            return int(rows)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = []
        for i in range(20):
            futures.append(pool.submit(writer, i))
            futures.append(pool.submit(reader, i))
        for fut in futures:
            fut.result()

    with db.get_connection() as conn:
        total = conn.execute("SELECT COUNT(*) FROM parking WHERE paid = 1").fetchone()[0]
        assert total == 20
