import streamlit as st
import sqlite3
import pandas as pd
from pathlib import Path
from streamlit_autorefresh import st_autorefresh

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATABASE_PATH = PROJECT_ROOT / "parking.db"

# ------------------ PAGE ------------------
st.set_page_config(page_title="Smart Parking", layout="wide")

# Poll gently instead of depending on a manual page reload. WAL + a timeout
# lets this read safely while the detector writes an entry, bill, or payment.
st_autorefresh(interval=2000, key="parking-dashboard-refresh")

# ------------------ CSS (PREMIUM UI) ------------------
st.markdown("""
<style>
body {
    background-color: #0e1117;
}

.metric-card {
    background: linear-gradient(145deg, #1f2229, #2a2e38);
    padding: 20px;
    border-radius: 15px;
    text-align: center;
    box-shadow: 0 4px 20px rgba(0,0,0,0.4);
    transition: 0.3s;
}
.metric-card:hover {
    transform: scale(1.05);
}

.big {
    font-size: 30px;
    font-weight: bold;
    color: white;
}

.label {
    color: #9ca3af;
    font-size: 14px;
}

.section {
    margin-top: 20px;
}
</style>
""", unsafe_allow_html=True)

# ------------------ SIDEBAR ------------------
st.sidebar.title("🚗 Smart Parking")
page = st.sidebar.radio("Navigate", ["Dashboard", "Payments", "Analytics"])

# ------------------ DB ------------------
conn = sqlite3.connect(DATABASE_PATH, timeout=5)
conn.execute("PRAGMA busy_timeout = 5000")
conn.execute("PRAGMA journal_mode = WAL")

conn.execute("""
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

df = pd.read_sql_query("SELECT * FROM parking", conn)

if df.empty:
    st.warning("⚠️ No data yet. Start detection.")
    st.stop()

df["status"] = df["exit_time"].apply(lambda x: "Active" if pd.isna(x) else "Exited")
df["payment"] = df["paid"].apply(lambda x: "Paid" if x == 1 else "Unpaid")

# ------------------ METRICS ------------------
total = len(df)
active = df[df["exit_time"].isnull()].shape[0]
revenue = df["amount"].fillna(0).sum()

total_slots = st.sidebar.number_input("Total Slots", min_value=1, value=10)
available = total_slots - active

# ================== DASHBOARD ==================
if page == "Dashboard":

    st.title("🚗 Dashboard Overview")

    col1, col2, col3, col4 = st.columns(4)

    col1.markdown(f"<div class='metric-card'><div class='big'>{total}</div><div class='label'>Total Vehicles</div></div>", unsafe_allow_html=True)
    col2.markdown(f"<div class='metric-card'><div class='big'>{active}</div><div class='label'>Occupied</div></div>", unsafe_allow_html=True)
    col3.markdown(f"<div class='metric-card'><div class='big'>{available}</div><div class='label'>Available</div></div>", unsafe_allow_html=True)
    col4.markdown(f"<div class='metric-card'><div class='big'>₹{round(revenue,2)}</div><div class='label'>Revenue</div></div>", unsafe_allow_html=True)

    st.markdown("<div class='section'></div>", unsafe_allow_html=True)

    # Gate Status
    pending = df[(df["exit_time"].notnull()) & (df["paid"] == 0)]

    st.subheader("🚧 Gate Status")

    if pending.empty:
        st.success("🟢 Gate OPEN")
    else:
        st.error("🔴 Gate CLOSED - Pending Payments")

    st.markdown("<div class='section'></div>", unsafe_allow_html=True)

    # Table
    st.subheader("📋 Parking Records")
    st.dataframe(df, use_container_width=True)


# ================== PAYMENTS ==================
elif page == "Payments":

    st.title("💳 Payment Center")

    pending = df[(df["exit_time"].notnull()) & (df["paid"] == 0)]

    if pending.empty:
        st.success("🎉 All payments cleared")
    else:
        for _, row in pending.iterrows():
            c1, c2, c3 = st.columns([2,2,1])

            c1.write(f"🚗 {row['plate']}")
            c2.write(f"💰 ₹{row['amount']}")

            if c3.button("Pay Now", key=row["plate"]):
                conn.execute("UPDATE parking SET paid=1 WHERE plate=?", (row["plate"],))
                conn.commit()
                st.success(f"Payment successful for {row['plate']}")
                st.rerun()


# ================== ANALYTICS ==================
elif page == "Analytics":

    st.title("📊 Analytics")

    chart_df = df[df["amount"].notnull()].copy()

    if not chart_df.empty:
        chart_df["date"] = pd.to_datetime(chart_df["entry_time"]).dt.date

        revenue_chart = chart_df.groupby("date")["amount"].sum()
        st.line_chart(revenue_chart)

        st.bar_chart(revenue_chart)
    else:
        st.info("No data for analytics yet")


# ------------------ FOOTER ------------------
st.markdown("---")
st.caption("🚀 AI Smart Parking System | Built with YOLOv8 + Streamlit")
