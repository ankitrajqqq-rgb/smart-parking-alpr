from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterator, Optional

# Always use the same database file, no matter which directory starts the
# detector or the Streamlit dashboard.
DATABASE_PATH = Path(__file__).resolve().parents[2] / "parking.db"

RATE_PER_HOUR = 20.0
MIN_BASE_FEE = 10.0

PLATE_PATTERN = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z]{1,2}[0-9]{4}$")

_ALTER_COLUMN_SQL: dict[str, str] = {
    "slot": "ALTER TABLE parking ADD COLUMN slot INTEGER",
    "duration_minutes": "ALTER TABLE parking ADD COLUMN duration_minutes REAL",
    "amount": "ALTER TABLE parking ADD COLUMN amount REAL",
    "paid": "ALTER TABLE parking ADD COLUMN paid INTEGER DEFAULT 0",
    "entry_image": "ALTER TABLE parking ADD COLUMN entry_image TEXT",
    "exit_image": "ALTER TABLE parking ADD COLUMN exit_image TEXT",
    "entry_conf": "ALTER TABLE parking ADD COLUMN entry_conf REAL",
    "exit_conf": "ALTER TABLE parking ADD COLUMN exit_conf REAL",
}


def validate_plate(plate: str) -> str:
    """Normalize and validate an Indian license plate string."""
    cleaned = re.sub(r"[^A-Z0-9]", "", plate.strip().upper())
    if not PLATE_PATTERN.match(cleaned):
        raise ValueError(f"Invalid license plate format: {plate!r}")
    return cleaned


def validate_slot(slot: int) -> int:
    """Validate parking slot number within 1..500."""
    slot_int = int(slot)
    if not (1 <= slot_int <= 500):
        raise ValueError(f"Slot must be between 1 and 500, got {slot_int}")
    return slot_int


def validate_confidence(conf: Optional[float]) -> Optional[float]:
    """Validate and round OCR confidence in [0.0, 1.0]."""
    if conf is None:
        return None
    val = float(conf)
    if not (0.0 <= val <= 1.0):
        raise ValueError(f"Confidence must be between 0.0 and 1.0, got {val}")
    return round(val, 4)


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """Open a short-lived WAL connection and close it deterministically."""
    conn = sqlite3.connect(DATABASE_PATH, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
    finally:
        conn.close()


_connect = get_connection


def _parking_columns(conn: sqlite3.Connection) -> set[str]:
    return {
        row["name"]
        for row in conn.execute("PRAGMA table_info(parking)").fetchall()
    }


def init_db() -> None:
    """Create or safely migrate the session-based parking table."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='parking'"
        )
        exists = cursor.fetchone() is not None

        if not exists:
            cursor.execute("""
                CREATE TABLE parking (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plate TEXT NOT NULL,
                    slot INTEGER,
                    entry_time TEXT,
                    exit_time TEXT,
                    duration_minutes REAL,
                    amount REAL,
                    paid INTEGER DEFAULT 0,
                    entry_image TEXT,
                    exit_image TEXT,
                    entry_conf REAL,
                    exit_conf REAL
                )
            """)
            conn.commit()
            return

        columns = {
            row["name"]
            for row in cursor.execute("PRAGMA table_info(parking)").fetchall()
        }

        table_info = cursor.execute("PRAGMA table_info(parking)").fetchall()
        plate_is_primary_key = any(
            row["name"] == "plate" and row["pk"] > 0 for row in table_info
        )
        plate_is_unique = False
        for index in cursor.execute("PRAGMA index_list(parking)").fetchall():
            if not index["unique"]:
                continue
            index_name = index["name"].replace('"', '""')
            indexed_columns = cursor.execute(
                f'PRAGMA index_info("{index_name}")'
            ).fetchall()
            if [column["name"] for column in indexed_columns] == ["plate"]:
                plate_is_unique = True
                break

        # Rebuild legacy schemas that prevent multiple sessions for one plate.
        if "id" not in columns or plate_is_primary_key or plate_is_unique:
            cursor.execute("ALTER TABLE parking RENAME TO parking_legacy")
            cursor.execute("""
                CREATE TABLE parking (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plate TEXT NOT NULL,
                    slot INTEGER,
                    entry_time TEXT,
                    exit_time TEXT,
                    duration_minutes REAL,
                    amount REAL,
                    paid INTEGER DEFAULT 0,
                    entry_image TEXT,
                    exit_image TEXT,
                    entry_conf REAL,
                    exit_conf REAL
                )
            """)
            legacy_columns = {
                row["name"]
                for row in cursor.execute(
                    "PRAGMA table_info(parking_legacy)"
                ).fetchall()
            }
            copy_columns = [
                name
                for name in (
                    "id",
                    "plate",
                    "slot",
                    "entry_time",
                    "exit_time",
                    "duration_minutes",
                    "amount",
                    "paid",
                    "entry_image",
                    "exit_image",
                    "entry_conf",
                    "exit_conf",
                )
                if name in legacy_columns
            ]
            select_columns = [
                f"COALESCE({name}, 0)" if name == "paid" else name
                for name in copy_columns
            ]
            insert_columns_sql = ", ".join(copy_columns)
            select_columns_sql = ", ".join(select_columns)
            cursor.execute(
                f"INSERT INTO parking ({insert_columns_sql}) "
                f"SELECT {select_columns_sql} FROM parking_legacy"
            )
            cursor.execute("DROP TABLE parking_legacy")
            conn.commit()
            return

        for col, alter_sql in _ALTER_COLUMN_SQL.items():
            if col not in columns:
                cursor.execute(alter_sql)
        conn.commit()


init_db()


def _parse_timestamp(ts: str) -> datetime:
    """Parse ISO-8601 or legacy `%Y-%m-%d %H:%M:%S` timestamps."""
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")


def format_duration(total_seconds: float) -> str:
    """Format elapsed seconds as `Hh Mm Ss`."""
    secs = max(1, int(round(total_seconds)))
    hours, rem = divmod(secs, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours}h {minutes}m {seconds}s"


def calculate_bill(
    entry_time: str,
    exit_time: Optional[str] = None,
    rate_per_hour: float = RATE_PER_HOUR,
    min_base_fee: float = MIN_BASE_FEE,
) -> tuple[str, float]:
    """Compute formatted duration (`Hh Mm Ss`) and exact fee (`₹`)."""
    entry_dt = _parse_timestamp(entry_time)
    exit_dt = _parse_timestamp(exit_time) if exit_time else datetime.now()

    elapsed_seconds = max(1.0, (exit_dt - entry_dt).total_seconds())
    pro_rata = (elapsed_seconds / 3600.0) * rate_per_hour
    amount = round(max(min_base_fee, pro_rata), 2)
    return format_duration(elapsed_seconds), amount


def get_active_sessions() -> list[tuple[str, int]]:
    """Return `(plate, slot)` for all currently parked vehicles."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT plate, slot FROM parking WHERE exit_time IS NULL AND slot IS NOT NULL"
        ).fetchall()
        return [(row["plate"], int(row["slot"])) for row in rows]


def get_active_session(plate: str) -> Optional[dict[str, Any]]:
    """Return the active (`exit_time IS NULL`) session for a plate, if any."""
    clean_plate = validate_plate(plate)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM parking WHERE plate = ? AND exit_time IS NULL ORDER BY id DESC LIMIT 1",
            (clean_plate,),
        ).fetchone()
        return dict(row) if row else None


def get_latest_session(plate: str) -> Optional[dict[str, Any]]:
    """Return the most recent session for a plate, if any."""
    clean_plate = validate_plate(plate)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM parking WHERE plate = ? ORDER BY id DESC LIMIT 1",
            (clean_plate,),
        ).fetchone()
        return dict(row) if row else None


def vehicle_entry(
    plate: str,
    slot: int,
    entry_image: Optional[str] = None,
    entry_conf: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """Insert a new active session unless the vehicle already has one."""
    clean_plate = validate_plate(plate)
    valid_slot = validate_slot(slot)
    conf_val = validate_confidence(entry_conf)
    now = datetime.now().isoformat(timespec="seconds")

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT * FROM parking WHERE plate = ? AND exit_time IS NULL ORDER BY id DESC LIMIT 1",
            (clean_plate,),
        ).fetchone()
        if existing is not None:
            print(f"[SKIP] Active session already exists for {clean_plate} (Slot #{existing['slot']})")
            conn.rollback()
            return None

        values: dict[str, Any] = {
            "plate": clean_plate,
            "slot": valid_slot,
            "entry_time": now,
            "exit_time": None,
            "duration_minutes": None,
            "amount": None,
            "paid": 0,
            "entry_image": entry_image,
            "exit_image": None,
            "entry_conf": conf_val,
            "exit_conf": None,
        }
        columns = _parking_columns(conn)
        if "vehicle_type" in columns:
            values["vehicle_type"] = "car"
        if "slot_id" in columns:
            values["slot_id"] = f"S-{valid_slot:02d}"
        if "status" in columns:
            values["status"] = "PARKED"

        insert_columns = ", ".join(values)
        placeholders = ", ".join("?" for _ in values)
        cursor = conn.execute(
            f"INSERT INTO parking ({insert_columns}) VALUES ({placeholders})",
            tuple(values.values()),
        )
        conn.commit()
        session_id = cursor.lastrowid
        print(f"[ENTRY] Session #{session_id} | Plate: {clean_plate} | Slot: #{valid_slot} | Time: {now}")
        row = conn.execute("SELECT * FROM parking WHERE id = ?", (session_id,)).fetchone()
        return dict(row) if row else None


def make_payment(session_id: int) -> bool:
    """Mark a billed session as paid by its session `id`."""
    sid = int(session_id)
    if sid < 1:
        raise ValueError(f"Invalid session_id: {session_id}")

    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, plate, amount, paid FROM parking WHERE id = ?",
            (sid,),
        ).fetchone()

        if row and row["amount"] is not None:
            updates: dict[str, Any] = {"paid": 1}
            if "status" in _parking_columns(conn):
                updates["status"] = "COMPLETED"
            set_clause = ", ".join(f"{column} = ?" for column in updates)
            conn.execute(
                f"UPDATE parking SET {set_clause} WHERE id = ?",
                (*updates.values(), sid),
            )
            conn.commit()
            print(
                f"Payment successful | Session #{sid} | Plate: {row['plate']} "
                f"| INR {row['amount']:.2f}"
            )
            return True

    print(f"No payable bill found for session #{sid}")
    return False


def vehicle_exit(
    plate: str,
    exit_image: Optional[str] = None,
    exit_conf: Optional[float] = None,
) -> dict[str, Any]:
    """Process vehicle exit: bill on first exit scan, then enforce payment."""
    clean_plate = validate_plate(plate)
    conf_val = validate_confidence(exit_conf)
    now = datetime.now().isoformat(timespec="seconds")

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        active = conn.execute(
            "SELECT * FROM parking WHERE plate = ? AND exit_time IS NULL ORDER BY id DESC LIMIT 1",
            (clean_plate,),
        ).fetchone()

        if active is not None:
            duration_str, amount = calculate_bill(active["entry_time"], now)
            elapsed_seconds = max(
                1.0,
                (_parse_timestamp(now) - _parse_timestamp(active["entry_time"])).total_seconds(),
            )
            duration_minutes = round(elapsed_seconds / 60.0, 2)

            updates: dict[str, Any] = {
                "exit_time": now,
                "duration_minutes": duration_minutes,
                "amount": amount,
                "exit_image": exit_image,
                "exit_conf": conf_val,
            }
            if "status" in _parking_columns(conn):
                updates["status"] = "PENDING_PAYMENT"
            set_clause = ", ".join(f"{column} = ?" for column in updates)
            conn.execute(
                f"UPDATE parking SET {set_clause} WHERE id = ?",
                (*updates.values(), active["id"]),
            )
            conn.commit()

            print(
                f"BILL GENERATED | Session #{active['id']} | Plate: {clean_plate} "
                f"| Duration: {duration_str} | Fee: INR {amount:.2f}"
            )
            return {
                "status": "BILLED",
                "allowed": False,
                "session_id": active["id"],
                "plate": clean_plate,
                "slot": active["slot"],
                "entry_time": active["entry_time"],
                "exit_time": now,
                "duration_str": duration_str,
                "duration_minutes": duration_minutes,
                "amount": amount,
                "paid": 0,
                "entry_image": active["entry_image"],
                "exit_image": exit_image,
                "entry_conf": active["entry_conf"],
                "exit_conf": conf_val,
            }

        latest = conn.execute(
            "SELECT * FROM parking WHERE plate = ? ORDER BY id DESC LIMIT 1",
            (clean_plate,),
        ).fetchone()

        if latest is None:
            return {"status": "NOT_FOUND", "allowed": False, "plate": clean_plate}

        if int(latest["paid"] or 0) == 0:
            print(
                f"EXIT BLOCKED | Session #{latest['id']} "
                f"| Pending: INR {latest['amount']:.2f}"
            )
            return {
                "status": "BLOCKED",
                "allowed": False,
                "session_id": latest["id"],
                "plate": clean_plate,
                "slot": latest["slot"],
                "entry_time": latest["entry_time"],
                "exit_time": latest["exit_time"],
                "duration_minutes": latest["duration_minutes"],
                "amount": latest["amount"],
                "paid": 0,
                "entry_image": latest["entry_image"],
                "exit_image": latest["exit_image"],
                "entry_conf": latest["entry_conf"],
                "exit_conf": latest["exit_conf"],
            }

        print(f"EXIT ALLOWED | Session #{latest['id']} | Plate: {clean_plate}")
        return {
            "status": "ALLOWED",
            "allowed": True,
            "session_id": latest["id"],
            "plate": clean_plate,
            "slot": latest["slot"],
            "entry_time": latest["entry_time"],
            "exit_time": latest["exit_time"],
            "duration_minutes": latest["duration_minutes"],
            "amount": latest["amount"],
            "paid": 1,
            "entry_image": latest["entry_image"],
            "exit_image": latest["exit_image"],
            "entry_conf": latest["entry_conf"],
            "exit_conf": latest["exit_conf"],
        }
