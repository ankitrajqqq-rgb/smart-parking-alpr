from datetime import datetime
import html
import sys
from pathlib import Path

import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CAPTURES_ROOT = (PROJECT_ROOT / "captures").resolve()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.database.db import (  # noqa: E402
    RATE_PER_HOUR,
    _parse_timestamp,
    format_duration,
    get_connection,
    init_db,
    make_payment,
)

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
    transform: scale(1.03);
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

.barrier-card {
    display: flex;
    align-items: center;
    gap: 24px;
    padding: 18px 24px;
    border-radius: 16px;
    box-shadow: 0 6px 20px rgba(0,0,0,0.35);
    margin-bottom: 10px;
}
.barrier-open {
    background: linear-gradient(135deg, #0b2e1b, #14432a);
    border: 1px solid #22c55e;
}
.barrier-closed {
    background: linear-gradient(135deg, #3a0d12, #58141c);
    border: 1px solid #ef4444;
}
.barrier-graphic {
    position: relative;
    width: 140px;
    height: 68px;
    flex-shrink: 0;
}
.barrier-post {
    position: absolute;
    left: 10px;
    bottom: 4px;
    width: 18px;
    height: 36px;
    background: #eab308;
    border: 2px solid #1f2937;
    border-radius: 4px;
}
.barrier-arm-open {
    position: absolute;
    left: 18px;
    bottom: 32px;
    width: 105px;
    height: 10px;
    background: repeating-linear-gradient(90deg, #22c55e, #22c55e 14px, #ffffff 14px, #ffffff 28px);
    border-radius: 5px;
    transform-origin: left center;
    transform: rotate(-32deg);
    box-shadow: 0 2px 8px rgba(0,0,0,0.4);
}
.barrier-arm-closed {
    position: absolute;
    left: 18px;
    bottom: 30px;
    width: 112px;
    height: 10px;
    background: repeating-linear-gradient(90deg, #ef4444, #ef4444 14px, #ffffff 14px, #ffffff 28px);
    border-radius: 5px;
    box-shadow: 0 2px 8px rgba(0,0,0,0.4);
}
.barrier-title {
    font-size: 20px;
    font-weight: 800;
    color: #ffffff;
    margin-bottom: 4px;
}
.barrier-sub {
    font-size: 14px;
    color: #e5e7eb;
}

.slot-card {
    border-radius: 14px;
    padding: 14px;
    margin-bottom: 12px;
    min-height: 132px;
    box-shadow: 0 4px 14px rgba(0,0,0,0.35);
    display: flex;
    flex-direction: column;
    justify-content: space-between;
}
.slot-free {
    background: linear-gradient(145deg, #0d2b1c, #133c27);
    border: 1px solid #22c55e;
}
.slot-occupied {
    background: linear-gradient(145deg, #351015, #4d171e);
    border: 1px solid #ef4444;
}
.slot-unpaid {
    background: linear-gradient(145deg, #3a2608, #52350b);
    border: 1px solid #f59e0b;
}
.slot-top {
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 13px;
    font-weight: 700;
    color: #f9fafb;
}
.slot-badge {
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 800;
}
.badge-free { background: #166534; color: #bbf7d0; }
.badge-occ { background: #991b1b; color: #fecaca; }
.badge-amb { background: #92400e; color: #fde68a; }
.slot-plate {
    font-size: 17px;
    font-weight: 800;
    color: #ffffff;
    letter-spacing: 0.5px;
    margin: 6px 0 4px 0;
}
.slot-meta {
    font-size: 12px;
    color: #d1d5db;
    line-height: 1.4;
}

.receipt-card {
    background: linear-gradient(145deg, #161b22, #1f2630);
    border: 1px solid #30363d;
    border-radius: 14px;
    padding: 18px 22px;
    margin-bottom: 14px;
    box-shadow: 0 4px 16px rgba(0,0,0,0.35);
}
.receipt-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    border-bottom: 1px solid #30363d;
    padding-bottom: 10px;
    margin-bottom: 12px;
    color: #f3f4f6;
    font-weight: 600;
    font-size: 16px;
}
.badge-paid {
    background: #14532d;
    color: #86efac;
    padding: 3px 10px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 700;
}
.badge-pending {
    background: #7f1d1d;
    color: #fca5a5;
    padding: 3px 10px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 700;
}
.receipt-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
    gap: 10px 18px;
    color: #d1d5db;
    font-size: 14px;
}
.receipt-item-label {
    color: #9ca3af;
    font-size: 12px;
}
.receipt-item-val {
    color: #ffffff;
    font-weight: 600;
}

.section {
    margin-top: 20px;
}
</style>
""", unsafe_allow_html=True)


def _format_row_duration(row: pd.Series) -> str:
    entry_time = row.get("entry_time")
    exit_time = row.get("exit_time")
    if pd.notna(entry_time) and pd.notna(exit_time):
        elapsed = max(
            1.0,
            (_parse_timestamp(str(exit_time)) - _parse_timestamp(str(entry_time))).total_seconds(),
        )
        return format_duration(elapsed)

    mins = row.get("duration_minutes")
    if pd.notna(mins):
        return format_duration(float(mins) * 60.0)
    return "—"


def _format_dwell_hms(entry_time: str) -> str:
    try:
        elapsed = max(0, int((datetime.now() - _parse_timestamp(entry_time)).total_seconds()))
        h, rem = divmod(elapsed, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"
    except Exception:
        return "00:00:00"


def _format_conf(val: object) -> str:
    if pd.notna(val):
        return f"{float(val) * 100:.1f}%"
    return "—"


def _esc(val: object) -> str:
    """HTML-escape dynamic strings before rendering inside unsafe_allow_html blocks."""
    return html.escape(str(val), quote=True)


def resolve_safe_capture_path(rel_path: object) -> Path | None:
    """Resolve a capture path strictly inside `captures/` if the file exists."""
    if not pd.notna(rel_path):
        return None
    raw = str(rel_path).strip()
    if not raw:
        return None
    candidate = (PROJECT_ROOT / raw).resolve()
    if not candidate.is_relative_to(CAPTURES_ROOT):
        return None
    return candidate if candidate.is_file() else None


def render_boom_barrier_card(pending_df: pd.DataFrame) -> None:
    """Render visual Boom Barrier Status Card on the Dashboard."""
    if pending_df.empty:
        st.markdown(
            """
            <div class="barrier-card barrier-open">
                <div class="barrier-graphic">
                    <div class="barrier-arm-open"></div>
                    <div class="barrier-post"></div>
                </div>
                <div>
                    <div class="barrier-title">🟢 GATE OPEN</div>
                    <div class="barrier-sub">All bills cleared — Boom barrier raised for incoming/outgoing vehicles.</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    else:
        latest_pending = pending_df.iloc[0]
        plate = _esc(latest_pending["plate"])
        slot = f"#{int(latest_pending['slot'])}" if pd.notna(latest_pending["slot"]) else "—"
        amt = float(latest_pending["amount"] or 0.0)
        st.markdown(
            f"""
            <div class="barrier-card barrier-closed">
                <div class="barrier-graphic">
                    <div class="barrier-arm-closed"></div>
                    <div class="barrier-post"></div>
                </div>
                <div>
                    <div class="barrier-title">🔴 GATE CLOSED — PENDING PAYMENT ({len(pending_df)})</div>
                    <div class="barrier-sub">
                        Awaiting payment for <strong>{plate}</strong> (Slot {_esc(slot)}) — <strong>₹{amt:.2f}</strong> due.
                    </div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )


def render_2d_parking_grid(df: pd.DataFrame, total_slots: int) -> None:
    """Render a 5-column live 2D Parking Lot Map for Slot 1..N."""
    active_by_slot: dict[int, pd.Series] = {}
    unpaid_by_slot: dict[int, pd.Series] = {}
    seen_slots: set[int] = set()

    for _, row in df.iterrows():
        slot_val = row.get("slot")
        if pd.isna(slot_val):
            continue
        slot_num = int(slot_val)
        if slot_num in seen_slots:
            continue
        seen_slots.add(slot_num)
        if pd.isna(row["exit_time"]):
            active_by_slot[slot_num] = row
        elif int(row["paid"] or 0) == 0:
            unpaid_by_slot[slot_num] = row

    for start in range(1, total_slots + 1, 5):
        cols = st.columns(5)
        for offset in range(5):
            slot_num = start + offset
            if slot_num > total_slots:
                break
            with cols[offset]:
                if slot_num in active_by_slot:
                    row = active_by_slot[slot_num]
                    dwell = _esc(_format_dwell_hms(str(row["entry_time"])))
                    plate = _esc(row["plate"])
                    entry_txt = _esc(row["entry_time"] or "—")
                    st.markdown(
                        f"""
                        <div class="slot-card slot-occupied">
                            <div class="slot-top">
                                <span>SLOT #{slot_num}</span>
                                <span class="slot-badge badge-occ">OCCUPIED</span>
                            </div>
                            <div class="slot-plate">🚙 {plate}</div>
                            <div class="slot-meta">
                                In: {entry_txt}<br/>
                                Dwell: <strong>{dwell}</strong>
                            </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                elif slot_num in unpaid_by_slot:
                    row = unpaid_by_slot[slot_num]
                    plate = _esc(row["plate"])
                    exit_txt = _esc(row["exit_time"] or "—")
                    amt = float(row["amount"] or 0.0)
                    st.markdown(
                        f"""
                        <div class="slot-card slot-unpaid">
                            <div class="slot-top">
                                <span>SLOT #{slot_num}</span>
                                <span class="slot-badge badge-amb">EXITING / UNPAID</span>
                            </div>
                            <div class="slot-plate">🚗 {plate}</div>
                            <div class="slot-meta">
                                Exit: {exit_txt}<br/>
                                Due: <strong>₹{amt:.2f}</strong>
                            </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                else:
                    st.markdown(
                        f"""
                        <div class="slot-card slot-free">
                            <div class="slot-top">
                                <span>SLOT #{slot_num}</span>
                                <span class="slot-badge badge-free">AVAILABLE</span>
                            </div>
                            <div class="slot-plate">🅿️ FREE BAY</div>
                            <div class="slot-meta">Ready for next vehicle</div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )


def render_receipt_card(row: pd.Series) -> None:
    """Render a Final Receipt / Billing Breakdown card for a billed session."""
    is_paid = int(row["paid"] or 0) == 1
    badge = "<span class='badge-paid'>PAID</span>" if is_paid else "<span class='badge-pending'>PENDING</span>"
    amount = float(row["amount"]) if pd.notna(row["amount"]) else 0.0
    duration_str = _esc(_format_row_duration(row))
    slot_display = _esc(f"#{int(row['slot'])}" if pd.notna(row["slot"]) else "—")
    plate = _esc(row["plate"])
    entry_txt = _esc(row["entry_time"] or "—")
    exit_txt = _esc(row["exit_time"] or "—")

    st.markdown(
        f"""
        <div class="receipt-card">
            <div class="receipt-header">
                <span>🧾 Final Receipt — Session #{int(row['id'])} ({plate})</span>
                {badge}
            </div>
            <div class="receipt-grid">
                <div><div class="receipt-item-label">Session ID</div><div class="receipt-item-val">#{int(row['id'])}</div></div>
                <div><div class="receipt-item-label">License Plate</div><div class="receipt-item-val">{plate}</div></div>
                <div><div class="receipt-item-label">Slot</div><div class="receipt-item-val">{slot_display}</div></div>
                <div><div class="receipt-item-label">Entry Time</div><div class="receipt-item-val">{entry_txt}</div></div>
                <div><div class="receipt-item-label">Exit Time</div><div class="receipt-item-val">{exit_txt}</div></div>
                <div><div class="receipt-item-label">Total Duration</div><div class="receipt-item-val">{duration_str}</div></div>
                <div><div class="receipt-item-label">Rate/Hr</div><div class="receipt-item-val">₹{RATE_PER_HOUR:.2f}/hr</div></div>
                <div><div class="receipt-item-label">Final Amount (₹)</div><div class="receipt-item-val">₹{amount:.2f}</div></div>
                <div><div class="receipt-item-label">Payment Status</div><div class="receipt-item-val">{'PAID' if is_paid else 'PENDING'}</div></div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_audit_trail(df: pd.DataFrame) -> None:
    """Render plate crop evidence thumbnails and OCR confidence scores."""
    with st.expander("📸 Visual Audit Trail (Plate Crop Evidence)", expanded=True):
        for _, row in df.head(10).iterrows():
            c1, c2, c3 = st.columns([2, 2, 2])
            slot_txt = f"#{int(row['slot'])}" if pd.notna(row["slot"]) else "—"
            with c1:
                st.markdown(f"**Session #{int(row['id'])} — {row['plate']}**")
                st.caption(
                    f"Slot: {slot_txt} | Status: {row['status']} | Payment: {row['payment']}"
                )
                st.caption(f"Entry: {row['entry_time'] or '—'}")
                st.caption(f"Exit: {row['exit_time'] or '—'}")
            with c2:
                st.caption(f"Entry Crop (OCR Conf: {_format_conf(row.get('entry_conf'))})")
                entry_file = resolve_safe_capture_path(row.get("entry_image"))
                if entry_file is not None:
                    st.image(str(entry_file), width=220)
                else:
                    st.info("No entry crop saved")
            with c3:
                st.caption(f"Exit Crop (OCR Conf: {_format_conf(row.get('exit_conf'))})")
                exit_file = resolve_safe_capture_path(row.get("exit_image"))
                if exit_file is not None:
                    st.image(str(exit_file), width=220)
                else:
                    st.info("No exit crop saved")
            st.markdown("---")


# ------------------ SIDEBAR ------------------
st.sidebar.title("🚗 Smart Parking")
page = st.sidebar.radio("Navigate", ["Dashboard", "Payments", "Analytics"])
total_slots = st.sidebar.number_input("Total Slots", min_value=1, max_value=500, value=10)

# ------------------ DB ------------------
init_db()
with get_connection() as conn:
    df = pd.read_sql_query("SELECT * FROM parking ORDER BY id DESC", conn)
    revenue_row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS revenue FROM parking WHERE paid = 1"
    ).fetchone()

if df.empty:
    st.warning("⚠️ No data yet. Start detection.")
    st.stop()

df["status"] = df["exit_time"].apply(lambda x: "Active" if pd.isna(x) else "Exited")
df["payment"] = df["paid"].apply(lambda x: "PAID" if int(x or 0) == 1 else "PENDING")

# ------------------ METRICS ------------------
total = len(df)
active = int(df["exit_time"].isnull().sum())
available = max(0, int(total_slots) - active)
revenue = float(revenue_row["revenue"])

# ================== DASHBOARD ==================
if page == "Dashboard":
    st.title("🚗 Dashboard Overview")

    col1, col2, col3, col4 = st.columns(4)
    col1.markdown(f"<div class='metric-card'><div class='big'>{total}</div><div class='label'>Total Sessions</div></div>", unsafe_allow_html=True)
    col2.markdown(f"<div class='metric-card'><div class='big'>{active}</div><div class='label'>Occupied</div></div>", unsafe_allow_html=True)
    col3.markdown(f"<div class='metric-card'><div class='big'>{available}</div><div class='label'>Available</div></div>", unsafe_allow_html=True)
    col4.markdown(f"<div class='metric-card'><div class='big'>₹{revenue:.2f}</div><div class='label'>Total Revenue (Paid)</div></div>", unsafe_allow_html=True)

    st.markdown("<div class='section'></div>", unsafe_allow_html=True)
    pending = df[(df["exit_time"].notnull()) & (df["paid"] == 0)]
    st.subheader("🚧 Boom Barrier Status")
    render_boom_barrier_card(pending)

    st.markdown("<div class='section'></div>", unsafe_allow_html=True)
    st.subheader("🗺️ Live 2D Parking Lot Map")
    render_2d_parking_grid(df, int(total_slots))

    billed = df[df["exit_time"].notnull()]
    if not billed.empty:
        st.markdown("<div class='section'></div>", unsafe_allow_html=True)
        st.subheader("🧾 Final Receipt / Billing Breakdown")
        render_receipt_card(billed.iloc[0])

    st.markdown("<div class='section'></div>", unsafe_allow_html=True)
    render_audit_trail(df)

    st.markdown("<div class='section'></div>", unsafe_allow_html=True)
    st.subheader("📋 Parking Sessions")
    st.dataframe(df, use_container_width=True, hide_index=True)

# ================== PAYMENTS ==================
elif page == "Payments":
    st.title("💳 Payment Center")

    pending = df[(df["exit_time"].notnull()) & (df["paid"] == 0)]

    if pending.empty:
        st.success("🎉 All payments cleared")
    else:
        for _, row in pending.iterrows():
            render_receipt_card(row)
            if st.button(f"Pay Now — Session #{int(row['id'])} (₹{float(row['amount']):.2f})", key=f"pay_{int(row['id'])}"):
                if make_payment(int(row["id"])):
                    st.success(f"Payment successful for {row['plate']} (Session #{int(row['id'])})")
                    st.rerun()
                else:
                    st.error(f"Could not process payment for Session #{int(row['id'])}")

    paid_df = df[(df["exit_time"].notnull()) & (df["paid"] == 1)]
    if not paid_df.empty:
        st.markdown("<div class='section'></div>", unsafe_allow_html=True)
        st.subheader("✅ Recent Paid Receipts")
        for _, row in paid_df.head(5).iterrows():
            render_receipt_card(row)

# ================== ANALYTICS ==================
elif page == "Analytics":
    st.title("📊 Analytics")

    chart_df = df[(df["paid"] == 1) & (df["amount"].notnull())].copy()

    if not chart_df.empty:
        chart_df["date"] = pd.to_datetime(chart_df["entry_time"], format="mixed").dt.date
        revenue_chart = chart_df.groupby("date")["amount"].sum()
        st.subheader("Paid Revenue by Date (₹)")
        st.line_chart(revenue_chart)
        st.bar_chart(revenue_chart)
    else:
        st.info("No paid sessions for analytics yet")

# ------------------ FOOTER ------------------
st.markdown("---")
st.caption("🚀 AI Smart Parking System | Built with YOLOv8 + EasyOCR + SQLite WAL + Streamlit")
