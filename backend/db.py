import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, TypeVar, Union

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

try:
    from supabase import create_client as create_supabase_client
except ImportError:
    create_supabase_client = None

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

T = TypeVar("T")


def format_now(dt: Optional[datetime] = None) -> str:
    return (dt or datetime.now()).strftime(TIME_FORMAT)


def format_iso(dt: Optional[datetime] = None) -> str:
    return (dt or datetime.now().astimezone()).isoformat()


def parse_time(ts: str) -> datetime:
    """Parse either local 'YYYY-MM-DD HH:MM:SS' or ISO-8601 timestamptz into naive local datetime."""
    if not ts:
        return datetime.now()
    cleaned = ts.strip()
    if "T" in cleaned or "+" in cleaned or cleaned.endswith("Z"):
        iso_str = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is not None:
            return dt.astimezone().replace(tzinfo=None)
        return dt
    return datetime.strptime(cleaned[:19], TIME_FORMAT)


def _normalize_session(row: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize Supabase or SQLite session row into consistent JSON-friendly types."""
    entry_raw = row.get("entry_time")
    exit_raw = row.get("exit_time")
    entry_str = format_now(parse_time(str(entry_raw))) if entry_raw else format_now()
    exit_str = format_now(parse_time(str(exit_raw))) if exit_raw else None
    amount = row.get("amount")
    return {
        "id": int(row["id"]),
        "plate": str(row["plate"]).upper(),
        "vehicle_type": str(row.get("vehicle_type") or "car").lower(),
        "slot_id": str(row["slot_id"]),
        "entry_time": entry_str,
        "exit_time": exit_str,
        "duration_minutes": (
            int(row["duration_minutes"])
            if row.get("duration_minutes") is not None
            else None
        ),
        "amount": round(float(amount), 2) if amount is not None else None,
        "status": str(row.get("status") or "PARKED"),
    }


class ParkingDB:
    """Supabase PostgreSQL repository with automatic local SQLite WAL fallback."""

    def __init__(
        self,
        db_path: Union[str, Path] = DEFAULT_DB_PATH,
        supabase_client: Optional[Any] = None,
        use_env_supabase: bool = True,
    ) -> None:
        self.db_path = str(db_path)
        self._is_memory = self.db_path == ":memory:"
        self._shared_conn: Optional[sqlite3.Connection] = None
        if self._is_memory:
            self._shared_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._shared_conn.row_factory = sqlite3.Row
        self.init_schema()

        self.supabase: Optional[Any] = supabase_client
        if self.supabase is None and use_env_supabase and not self._is_memory:
            url = os.getenv("SUPABASE_URL", "").strip()
            key = os.getenv("SUPABASE_KEY", "").strip()
            if url and key and "your-project-id" not in url and create_supabase_client:
                try:
                    self.supabase = create_supabase_client(url, key)
                except Exception as err:
                    print(f"[DB] Supabase client init failed, using SQLite fallback: {err}")
                    self.supabase = None

    @property
    def is_cloud_enabled(self) -> bool:
        return self.supabase is not None

    def _sb_or_fallback(self, sb_fn: Callable[[], T], local_fn: Callable[[], T]) -> T:
        if self.supabase is None:
            return local_fn()
        try:
            return sb_fn()
        except Exception as err:
            print(f"[DB] Supabase unreachable, falling back to SQLite: {err}")
            return local_fn()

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

    def _parse_settings_map(self, raw: Dict[str, str]) -> Dict[str, Any]:
        return {
            "total_slots": int(float(raw.get("total_slots", DEFAULT_SETTINGS["total_slots"]))),
            "rate_car": float(raw.get("rate_car", DEFAULT_SETTINGS["rate_car"])),
            "rate_motorcycle": float(raw.get("rate_motorcycle", DEFAULT_SETTINGS["rate_motorcycle"])),
            "rate_truck": float(raw.get("rate_truck", DEFAULT_SETTINGS["rate_truck"])),
            "rate_bus": float(raw.get("rate_bus", DEFAULT_SETTINGS["rate_bus"])),
            "min_charge": float(raw.get("min_charge", DEFAULT_SETTINGS["min_charge"])),
        }

    def get_settings(self) -> Dict[str, Any]:
        def sb_fn() -> Dict[str, Any]:
            assert self.supabase is not None
            resp = self.supabase.table("parking_settings").select("key, value").execute()
            raw = {row["key"]: str(row["value"]) for row in (resp.data or [])}
            return self._parse_settings_map(raw)

        def local_fn() -> Dict[str, Any]:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT key, value FROM settings").fetchall()
                raw = {row["key"]: row["value"] for row in rows}
                return self._parse_settings_map(raw)
            finally:
                self._close(conn)

        return self._sb_or_fallback(sb_fn, local_fn)

    def update_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        allowed = set(DEFAULT_SETTINGS.keys())
        filtered = {k: str(v) for k, v in updates.items() if k in allowed and v is not None}

        def local_update() -> None:
            conn = self._connect()
            try:
                for key, value in filtered.items():
                    conn.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                        (key, value),
                    )
                conn.commit()
            finally:
                self._close(conn)

        def sb_fn() -> Dict[str, Any]:
            assert self.supabase is not None
            if filtered:
                rows = [{"key": k, "value": v} for k, v in filtered.items()]
                self.supabase.table("parking_settings").upsert(rows).execute()
            local_update()
            return self.get_settings()

        def local_fn() -> Dict[str, Any]:
            local_update()
            return self.get_settings()

        return self._sb_or_fallback(sb_fn, local_fn)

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
        vtype = (vehicle_type or "car").lower()
        plate_norm = plate.upper()
        local_ts = entry_time or format_now()
        iso_ts = (
            parse_time(entry_time).astimezone().isoformat()
            if entry_time
            else format_iso()
        )

        def sb_fn() -> Dict[str, Any]:
            assert self.supabase is not None
            resp = (
                self.supabase.table("parking_sessions")
                .insert(
                    {
                        "plate": plate_norm,
                        "vehicle_type": vtype,
                        "slot_id": slot_id,
                        "entry_time": iso_ts,
                        "status": "PARKED",
                    }
                )
                .execute()
            )
            return _normalize_session(resp.data[0])

        def local_fn() -> Dict[str, Any]:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO parking (plate, vehicle_type, slot_id, entry_time, status)
                    VALUES (?, ?, ?, ?, 'PARKED')
                    """,
                    (plate_norm, vtype, slot_id, local_ts),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM parking WHERE id = ?", (cur.lastrowid,)
                ).fetchone()
                return _normalize_session(dict(row))
            finally:
                self._close(conn)

        return self._sb_or_fallback(sb_fn, local_fn)

    def get_session_by_id(self, session_id: int) -> Optional[Dict[str, Any]]:
        def sb_fn() -> Optional[Dict[str, Any]]:
            assert self.supabase is not None
            resp = (
                self.supabase.table("parking_sessions")
                .select("*")
                .eq("id", session_id)
                .limit(1)
                .execute()
            )
            return _normalize_session(resp.data[0]) if resp.data else None

        def local_fn() -> Optional[Dict[str, Any]]:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM parking WHERE id = ?", (session_id,)
                ).fetchone()
                return _normalize_session(dict(row)) if row else None
            finally:
                self._close(conn)

        return self._sb_or_fallback(sb_fn, local_fn)

    def get_active_session_by_plate(self, plate: str) -> Optional[Dict[str, Any]]:
        plate_norm = plate.upper()

        def sb_fn() -> Optional[Dict[str, Any]]:
            assert self.supabase is not None
            resp = (
                self.supabase.table("parking_sessions")
                .select("*")
                .eq("plate", plate_norm)
                .neq("status", "COMPLETED")
                .order("id", desc=True)
                .limit(1)
                .execute()
            )
            return _normalize_session(resp.data[0]) if resp.data else None

        def local_fn() -> Optional[Dict[str, Any]]:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT * FROM parking
                    WHERE plate = ? AND status != 'COMPLETED'
                    ORDER BY id DESC LIMIT 1
                    """,
                    (plate_norm,),
                ).fetchone()
                return _normalize_session(dict(row)) if row else None
            finally:
                self._close(conn)

        return self._sb_or_fallback(sb_fn, local_fn)

    def get_active_sessions(self) -> List[Dict[str, Any]]:
        def sb_fn() -> List[Dict[str, Any]]:
            assert self.supabase is not None
            resp = (
                self.supabase.table("parking_sessions")
                .select("*")
                .neq("status", "COMPLETED")
                .order("id", desc=False)
                .execute()
            )
            return [_normalize_session(r) for r in (resp.data or [])]

        def local_fn() -> List[Dict[str, Any]]:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM parking WHERE status != 'COMPLETED' ORDER BY id ASC"
                ).fetchall()
                return [_normalize_session(dict(r)) for r in rows]
            finally:
                self._close(conn)

        return self._sb_or_fallback(sb_fn, local_fn)

    def initiate_exit(
        self, session_id: int, exit_time: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        session = self.get_session_by_id(session_id)
        if not session:
            return None
        if session["status"] in ("COMPLETED", "PENDING_PAYMENT"):
            return session

        local_exit = exit_time or format_now()
        iso_exit = (
            parse_time(exit_time).astimezone().isoformat()
            if exit_time
            else format_iso()
        )
        duration_minutes, amount = self.calculate_fee(
            session["entry_time"], local_exit, session["vehicle_type"]
        )

        def sb_fn() -> Optional[Dict[str, Any]]:
            assert self.supabase is not None
            resp = (
                self.supabase.table("parking_sessions")
                .update(
                    {
                        "exit_time": iso_exit,
                        "duration_minutes": duration_minutes,
                        "amount": amount,
                        "status": "PENDING_PAYMENT",
                    }
                )
                .eq("id", session_id)
                .execute()
            )
            return _normalize_session(resp.data[0]) if resp.data else None

        def local_fn() -> Optional[Dict[str, Any]]:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE parking
                    SET exit_time = ?, duration_minutes = ?, amount = ?, status = 'PENDING_PAYMENT'
                    WHERE id = ?
                    """,
                    (local_exit, duration_minutes, amount, session_id),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM parking WHERE id = ?", (session_id,)
                ).fetchone()
                return _normalize_session(dict(row)) if row else None
            finally:
                self._close(conn)

        return self._sb_or_fallback(sb_fn, local_fn)

    def complete_payment(self, session_id: int) -> Optional[Dict[str, Any]]:
        session = self.get_session_by_id(session_id)
        if not session:
            return None
        if session["status"] == "PARKED":
            session = self.initiate_exit(session_id)
        if not session:
            return None

        def sb_fn() -> Optional[Dict[str, Any]]:
            assert self.supabase is not None
            resp = (
                self.supabase.table("parking_sessions")
                .update({"status": "COMPLETED"})
                .eq("id", session_id)
                .execute()
            )
            return _normalize_session(resp.data[0]) if resp.data else None

        def local_fn() -> Optional[Dict[str, Any]]:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE parking SET status = 'COMPLETED' WHERE id = ?",
                    (session_id,),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM parking WHERE id = ?", (session_id,)
                ).fetchone()
                return _normalize_session(dict(row)) if row else None
            finally:
                self._close(conn)

        return self._sb_or_fallback(sb_fn, local_fn)

    def fast_forward_session(
        self, session_id: int, minutes: int
    ) -> Optional[Dict[str, Any]]:
        session = self.get_session_by_id(session_id)
        if not session or session["status"] != "PARKED":
            return None
        new_entry = parse_time(session["entry_time"]) - timedelta(minutes=minutes)
        new_entry_local = format_now(new_entry)
        new_entry_iso = new_entry.astimezone().isoformat()

        def sb_fn() -> Optional[Dict[str, Any]]:
            assert self.supabase is not None
            resp = (
                self.supabase.table("parking_sessions")
                .update({"entry_time": new_entry_iso})
                .eq("id", session_id)
                .execute()
            )
            return _normalize_session(resp.data[0]) if resp.data else None

        def local_fn() -> Optional[Dict[str, Any]]:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE parking SET entry_time = ? WHERE id = ?",
                    (new_entry_local, session_id),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM parking WHERE id = ?", (session_id,)
                ).fetchone()
                return _normalize_session(dict(row)) if row else None
            finally:
                self._close(conn)

        return self._sb_or_fallback(sb_fn, local_fn)

    def list_sessions(
        self, search: Optional[str] = None, status: Optional[str] = None, limit: int = 200
    ) -> List[Dict[str, Any]]:
        def sb_fn() -> List[Dict[str, Any]]:
            assert self.supabase is not None
            query = (
                self.supabase.table("parking_sessions")
                .select("*")
                .order("id", desc=True)
                .limit(limit)
            )
            if status and status != "ALL":
                query = query.eq("status", status)
            resp = query.execute()
            items = [_normalize_session(r) for r in (resp.data or [])]
            if search:
                q = search.upper()
                items = [
                    s
                    for s in items
                    if q in s["plate"].upper() or q in s["slot_id"].upper()
                ]
            return items

        def local_fn() -> List[Dict[str, Any]]:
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
                return [_normalize_session(dict(r)) for r in rows]
            finally:
                self._close(conn)

        return self._sb_or_fallback(sb_fn, local_fn)

    def get_total_revenue(self) -> float:
        def sb_fn() -> float:
            assert self.supabase is not None
            resp = (
                self.supabase.table("parking_sessions")
                .select("amount")
                .eq("status", "COMPLETED")
                .execute()
            )
            total = sum(float(r["amount"] or 0.0) for r in (resp.data or []))
            return round(total, 2)

        def local_fn() -> float:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT COALESCE(SUM(amount), 0.0) AS total FROM parking WHERE status = 'COMPLETED'"
                ).fetchone()
                return round(float(row["total"] if row else 0.0), 2)
            finally:
                self._close(conn)

        return self._sb_or_fallback(sb_fn, local_fn)

    def get_daily_revenue(self, days: int = 7) -> List[Dict[str, Any]]:
        def sb_fn() -> List[Dict[str, Any]]:
            assert self.supabase is not None
            resp = (
                self.supabase.table("parking_sessions")
                .select("entry_time, exit_time, amount")
                .eq("status", "COMPLETED")
                .execute()
            )
            buckets: Dict[str, Dict[str, Any]] = {}
            for r in resp.data or []:
                ts = str(r.get("exit_time") or r.get("entry_time") or "")
                day = format_now(parse_time(ts))[:10] if ts else format_now()[:10]
                if day not in buckets:
                    buckets[day] = {"day": day, "revenue": 0.0, "sessions": 0}
                buckets[day]["revenue"] = round(
                    buckets[day]["revenue"] + float(r.get("amount") or 0.0), 2
                )
                buckets[day]["sessions"] += 1
            ordered = sorted(buckets.values(), key=lambda x: x["day"])
            return ordered[-days:]

        def local_fn() -> List[Dict[str, Any]]:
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

        return self._sb_or_fallback(sb_fn, local_fn)
