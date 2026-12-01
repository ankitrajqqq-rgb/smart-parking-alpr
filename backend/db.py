import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = PROJECT_ROOT / "parking.db"

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

DEFAULT_SETTINGS: Dict[str, Any] = {
    "total_slots": 12,
    "rate_car": 20.0,
    "rate_motorcycle": 10.0,
    "rate_truck": 40.0,
    "rate_bus": 40.0,
    "min_charge": 10.0,
}


def format_now(dt: Optional[datetime] = None) -> str:
    return (dt or datetime.now()).strftime(TIME_FORMAT)


def parse_time(ts: str) -> datetime:
    return datetime.strptime(ts, TIME_FORMAT)


class ParkingDB:
    """Thread-safe SQLite WAL persistence for multi-session parking & settings."""

    def __init__(self, db_path: Union[str, Path] = DEFAULT_DB_PATH) -> None:
        self.db_path = str(db_path)
        self._is_memory = self.db_path == ":memory:"
        # Keep a persistent connection for in-memory DBs; use short-lived or shared
        # thread-safe connections with WAL + busy_timeout for file DBs.
        self._shared_conn: Optional[sqlite3.Connection] = None
        if self._is_memory:
            self._shared_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._shared_conn.row_factory = sqlite3.Row
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        if self._shared_conn is not None:
            return self._shared_conn
        conn = sqlite3.connect(self.db_path, timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn

    def _close(self, conn: sqlite3.Connection) -> None:
        if self._shared_conn is None:
            conn.close()

    def init_schema(self) -> None:
        conn = self._connect()
        try:
            # Check if an older single-session table exists and migrate it.
            cols = [
                row["name"]
                for row in conn.execute("PRAGMA table_info(parking)").fetchall()
            ]
            if cols and "id" not in cols:
                self._migrate_legacy_table(conn)

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS parking (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plate TEXT NOT NULL,
                    vehicle_type TEXT NOT NULL DEFAULT 'car',
                    slot_id TEXT NOT NULL,
                    entry_time TEXT NOT NULL,
                    exit_time TEXT,
                    duration_minutes INTEGER,
                    amount REAL,
                    status TEXT NOT NULL DEFAULT 'PARKED'
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_parking_status ON parking(status)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_parking_plate ON parking(plate)"
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )

            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (key, str(value)),
                )
            conn.commit()
        finally:
            self._close(conn)

    def _migrate_legacy_table(self, conn: sqlite3.Connection) -> None:
        """Migrate legacy (plate PK, slot INTEGER, paid INTEGER) rows into multi-session schema."""
        legacy_rows = conn.execute("SELECT * FROM parking").fetchall()
        conn.execute("ALTER TABLE parking RENAME TO parking_legacy_backup")
        conn.execute(
            """
            CREATE TABLE parking (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plate TEXT NOT NULL,
                vehicle_type TEXT NOT NULL DEFAULT 'car',
                slot_id TEXT NOT NULL,
                entry_time TEXT NOT NULL,
                exit_time TEXT,
                duration_minutes INTEGER,
                amount REAL,
                status TEXT NOT NULL DEFAULT 'PARKED'
            )
            """
        )
        for row in legacy_rows:
            row_dict = dict(row)
            slot_num = row_dict.get("slot") or 1
            slot_id = f"S-{int(slot_num):02d}"
            entry_time = row_dict.get("entry_time") or format_now()
            exit_time = row_dict.get("exit_time")
            amount = row_dict.get("amount")
            paid = row_dict.get("paid") or 0

            if exit_time is None:
                status = "PARKED"
            elif paid == 1:
                status = "COMPLETED"
            else:
                status = "PENDING_PAYMENT"

            duration_minutes = None
            if exit_time and entry_time:
                try:
                    delta = parse_time(exit_time) - parse_time(entry_time)
                    duration_minutes = max(1, int(round(delta.total_seconds() / 60)))
                except ValueError:
                    duration_minutes = None

            conn.execute(
                """
                INSERT INTO parking (plate, vehicle_type, slot_id, entry_time, exit_time, duration_minutes, amount, status)
                VALUES (?, 'car', ?, ?, ?, ?, ?, ?)
                """,
                (
                    row_dict["plate"],
                    slot_id,
                    entry_time,
                    exit_time,
                    duration_minutes,
                    amount,
                    status,
                ),
            )
        conn.execute("DROP TABLE parking_legacy_backup")

    def get_settings(self) -> Dict[str, Any]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            raw = {row["key"]: row["value"] for row in rows}
            return {
                "total_slots": int(float(raw.get("total_slots", DEFAULT_SETTINGS["total_slots"]))),
                "rate_car": float(raw.get("rate_car", DEFAULT_SETTINGS["rate_car"])),
                "rate_motorcycle": float(raw.get("rate_motorcycle", DEFAULT_SETTINGS["rate_motorcycle"])),
                "rate_truck": float(raw.get("rate_truck", DEFAULT_SETTINGS["rate_truck"])),
                "rate_bus": float(raw.get("rate_bus", DEFAULT_SETTINGS["rate_bus"])),
                "min_charge": float(raw.get("min_charge", DEFAULT_SETTINGS["min_charge"])),
            }
        finally:
            self._close(conn)

    def update_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        allowed = set(DEFAULT_SETTINGS.keys())
        conn = self._connect()
        try:
            for key, value in updates.items():
                if key in allowed and value is not None:
                    conn.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                        (key, str(value)),
                    )
            conn.commit()
        finally:
            self._close(conn)
        return self.get_settings()

    def calculate_fee(
        self,
        entry_time: str,
        exit_time: Optional[str] = None,
        vehicle_type: str = "car",
        settings: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, float]:
        cfg = settings or self.get_settings()
        start = parse_time(entry_time)
        end = parse_time(exit_time) if exit_time else datetime.now()
        elapsed_seconds = max(0.0, (end - start).total_seconds())
        duration_minutes = max(1, int(round(elapsed_seconds / 60.0)))

        rate_key = f"rate_{vehicle_type.lower()}"
        hourly_rate = float(cfg.get(rate_key, cfg["rate_car"]))
        min_charge = float(cfg.get("min_charge", 10.0))

        raw_amount = round((duration_minutes / 60.0) * hourly_rate, 2)
        amount = round(max(min_charge, raw_amount), 2)
        return duration_minutes, amount

    def create_session(
        self,
        plate: str,
        vehicle_type: str,
        slot_id: str,
        entry_time: Optional[str] = None,
    ) -> Dict[str, Any]:
        ts = entry_time or format_now()
        vtype = (vehicle_type or "car").lower()
        conn = self._connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO parking (plate, vehicle_type, slot_id, entry_time, status)
                VALUES (?, ?, ?, ?, 'PARKED')
                """,
                (plate.upper(), vtype, slot_id, ts),
            )
            conn.commit()
            session_id = cur.lastrowid
            row = conn.execute("SELECT * FROM parking WHERE id = ?", (session_id,)).fetchone()
            return dict(row)
        finally:
            self._close(conn)

    def get_session_by_id(self, session_id: int) -> Optional[Dict[str, Any]]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM parking WHERE id = ?", (session_id,)).fetchone()
            return dict(row) if row else None
        finally:
            self._close(conn)

    def get_active_session_by_plate(self, plate: str) -> Optional[Dict[str, Any]]:
        conn = self._connect()
        try:
            row = conn.execute(
                """
                SELECT * FROM parking
                WHERE plate = ? AND status != 'COMPLETED'
                ORDER BY id DESC LIMIT 1
                """,
                (plate.upper(),),
            ).fetchone()
            return dict(row) if row else None
        finally:
            self._close(conn)

    def get_active_sessions(self) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM parking WHERE status != 'COMPLETED' ORDER BY id ASC"
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            self._close(conn)

    def initiate_exit(
        self, session_id: int, exit_time: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        session = self.get_session_by_id(session_id)
        if not session:
            return None
        if session["status"] == "COMPLETED":
            return session
        if session["status"] == "PENDING_PAYMENT":
            return session

        exit_ts = exit_time or format_now()
        duration_minutes, amount = self.calculate_fee(
            session["entry_time"], exit_ts, session["vehicle_type"]
        )
        conn = self._connect()
        try:
            conn.execute(
                """
                UPDATE parking
                SET exit_time = ?, duration_minutes = ?, amount = ?, status = 'PENDING_PAYMENT'
                WHERE id = ?
                """,
                (exit_ts, duration_minutes, amount, session_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM parking WHERE id = ?", (session_id,)).fetchone()
            return dict(row) if row else None
        finally:
            self._close(conn)

    def complete_payment(self, session_id: int) -> Optional[Dict[str, Any]]:
        session = self.get_session_by_id(session_id)
        if not session:
            return None
        if session["status"] == "PARKED":
            session = self.initiate_exit(session_id)
        if not session:
            return None

        conn = self._connect()
        try:
            conn.execute(
                "UPDATE parking SET status = 'COMPLETED' WHERE id = ?",
                (session_id,),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM parking WHERE id = ?", (session_id,)).fetchone()
            return dict(row) if row else None
        finally:
            self._close(conn)

    def fast_forward_session(self, session_id: int, minutes: int) -> Optional[Dict[str, Any]]:
        session = self.get_session_by_id(session_id)
        if not session or session["status"] != "PARKED":
            return None
        new_entry = parse_time(session["entry_time"]) - timedelta(minutes=minutes)
        new_entry_str = format_now(new_entry)
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE parking SET entry_time = ? WHERE id = ?",
                (new_entry_str, session_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM parking WHERE id = ?", (session_id,)).fetchone()
            return dict(row) if row else None
        finally:
            self._close(conn)

    def list_sessions(
        self, search: Optional[str] = None, status: Optional[str] = None, limit: int = 200
    ) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            query = "SELECT * FROM parking WHERE 1=1"
            params: List[Any] = []
            if search:
                query += " AND (UPPER(plate) LIKE ? OR UPPER(slot_id) LIKE ?)"
                like = f"%{search.upper()}%"
                params.extend([like, like])
            if status and status != "ALL":
                query += " AND status = ?"
                params.append(status)
            query += " ORDER BY id DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]
        finally:
            self._close(conn)

    def get_total_revenue(self) -> float:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COALESCE(SUM(amount), 0.0) AS total FROM parking WHERE status = 'COMPLETED'"
            ).fetchone()
            return round(float(row["total"] if row else 0.0), 2)
        finally:
            self._close(conn)

    def get_daily_revenue(self, days: int = 7) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT substr(COALESCE(exit_time, entry_time), 1, 10) AS day,
                       COALESCE(SUM(amount), 0.0) AS revenue,
                       COUNT(*) AS sessions
                FROM parking
                WHERE status = 'COMPLETED'
                GROUP BY day
                ORDER BY day DESC
                LIMIT ?
                """,
                (days,),
            ).fetchall()
            result = [
                {
                    "day": row["day"],
                    "revenue": round(float(row["revenue"]), 2),
                    "sessions": int(row["sessions"]),
                }
                for row in rows
            ]
            result.reverse()
            return result
        finally:
            self._close(conn)
