import sqlite3
from datetime import datetime
from pathlib import Path

# Always use the same database file, no matter which directory starts the
# detector or the Streamlit dashboard.
DATABASE_PATH = Path(__file__).resolve().parents[2] / "parking.db"


def _connect():
    """Open a short-lived connection that cooperates with the dashboard."""
    conn = sqlite3.connect(DATABASE_PATH, timeout=5)
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


conn = _connect()
cursor = conn.cursor()

# 🔥 UPDATED TABLE
cursor.execute("""
CREATE TABLE IF NOT EXISTS parking (
    plate TEXT PRIMARY KEY,
    slot INTEGER,
    entry_time TEXT,
    exit_time TEXT,
    amount REAL,
    paid INTEGER DEFAULT 0
)
""")
conn.commit()

RATE_PER_HOUR = 20


def calculate_bill(entry_time):
    entry = datetime.strptime(entry_time, "%Y-%m-%d %H:%M:%S")
    now = datetime.now()

    hours = (now - entry).total_seconds() / 3600
    amount = round(hours * RATE_PER_HOUR, 2)

    return amount


# 🚗 ENTRY
def vehicle_entry(plate, slot):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    cursor.execute("SELECT * FROM parking WHERE plate=?", (plate,))
    data = cursor.fetchone()

    if data is None:
        cursor.execute(
            "INSERT INTO parking (plate, slot, entry_time, exit_time, amount, paid) VALUES (?, ?, ?, ?, ?, ?)",
            (plate, slot, now, None, None, 0)
        )
        conn.commit()

        print(f"[ENTRY] Plate: {plate} | Slot: {slot} | Time: {now}")


# 💰 PAYMENT FUNCTION
def make_payment(plate):
    cursor.execute("SELECT * FROM parking WHERE plate=?", (plate,))
    data = cursor.fetchone()

    if data and data[4] is not None:
        cursor.execute("UPDATE parking SET paid=1 WHERE plate=?", (plate,))
        conn.commit()

        print(f"💰 Payment Successful for {plate}")
        return True

    print("❌ No bill found")
    return False


# 🚪 EXIT (WITH PAYMENT CHECK)
def vehicle_exit(plate):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    cursor.execute("SELECT * FROM parking WHERE plate=?", (plate,))
    data = cursor.fetchone()

    if data:
        entry_time = data[2]
        exit_time = data[3]
        paid = data[5]

        # 🔥 FIRST TIME EXIT → CALCULATE BILL
        if exit_time is None:
            amount = calculate_bill(entry_time)

            cursor.execute(
                "UPDATE parking SET exit_time=?, amount=? WHERE plate=?",
                (now, amount, plate)
            )
            conn.commit()

            print(f"💰 BILL GENERATED: ₹{amount}")
            print("👉 Please make payment before exit")

            return False  # block exit

        # 🔥 SECOND TIME → CHECK PAYMENT
        elif paid == 0:
            print("❌ Payment not done. Exit blocked.")
            return False

        else:
            print(f"🚪 EXIT ALLOWED: {plate}")
            return True

    return False
