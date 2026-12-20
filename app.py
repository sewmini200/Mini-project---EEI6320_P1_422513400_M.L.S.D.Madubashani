from datetime import date, time, timedelta
import html
import sqlite3

import pandas as pd
import streamlit as st

from database import (
    init_db,
    reset_database,
    get_connection,
    get_rooms,
    get_requests,
    get_messages,
    add_request,
    set_room_availability,
)
from workflow import (
    run_full_allocation,
    simulate_room_fault_and_reallocate,
)
from evaluation import (
    evaluate_all_policies,
    evaluate_random_datasets,
    compute_metrics,
    make_all_policies_figure,
)

DEFAULT_DATE = "2026-12-21"
TIME_SLOTS = ["08:00-10:00", "10:00-12:00", "13:00-15:00", "15:00-17:00"]


# ------------------------------------------------------------
# Helper functions (only app.py needs to change)
# ------------------------------------------------------------
def split_date_slot(raw_slot):
    if raw_slot and "|" in raw_slot:
        d_part, t_part = raw_slot.split("|", 1)
        return d_part.strip(), t_part.strip()
    return DEFAULT_DATE, (raw_slot or "").strip()


def combine_date_slot(date_obj, time_str):
    return f"{date_obj.strftime('%Y-%m-%d')} | {time_str}"


def ensure_dates_in_requests():
    conn = get_connection()
    rows = conn.execute("SELECT req_id, time_slot FROM requests").fetchall()
    for row in rows:
        if "|" not in (row["time_slot"] or ""):
            new_slot = f"{DEFAULT_DATE} | {row['time_slot']}"
            conn.execute("UPDATE requests SET time_slot = ? WHERE req_id = ?", (new_slot, row["req_id"]))
    conn.commit()
    conn.close()


def add_room_ui(room_id, name, room_type, capacity, equipment, energy_kwh_per_hr):
    conn = get_connection()
    conn.execute(
        """
        INSERT INTO rooms (room_id, name, room_type, capacity, equipment, energy_kwh_per_hr, is_available)
        VALUES (?, ?, ?, ?, ?, ?, 1)
        """,
        (room_id.strip().upper(), name.strip(), room_type, int(capacity), equipment, float(energy_kwh_per_hr)),
    )
    conn.commit()
    conn.close()


def delete_room_ui(room_id):
    conn = get_connection()
    conn.execute(
        "UPDATE requests SET status = 'Pending', assigned_room = NULL, reason = '' WHERE assigned_room = ?",
        (room_id,),
    )
    conn.execute("DELETE FROM rooms WHERE room_id = ?", (room_id,))
    conn.commit()
    conn.close()


# ------------------------------------------------------------
# Page configuration & professional green CSS theme
# ------------------------------------------------------------
st.set_page_config(
    page_title="Campus Resource Management System",
    layout="wide",
)

st.markdown(
    """
    <style>
        /* Hide Deploy button, toolbar, print/theme menu, status widget & footer */
        #MainMenu {display: none !important; visibility: hidden !important;}
        .stAppDeployButton {display: none !important; visibility: hidden !important;}
        [data-testid="stDeployButton"] {display: none !important; visibility: hidden !important;}
        [data-testid="stToolbarActions"] {display: none !important; visibility: hidden !important;}
        [data-testid="stMainMenu"] {display: none !important; visibility: hidden !important;}
        [data-testid="stStatusWidget"] {display: none !important; visibility: hidden !important;}
        footer {display: none !important; visibility: hidden !important;}
        header[data-testid="stHeader"] {background: #f5f9f6 !important; height: 2.2rem !important;}

        /* Global palette */
        .stApp, [data-testid="stAppViewContainer"] {
            background-color: #f5f9f6 !important;
            color: #132a1c !important;
            font-family: "Segoe UI", "Inter", system-ui, sans-serif;
        }
        [data-testid="stSidebar"] {
            background-color: #ebf4ee !important;
            border-right: 1px solid #c6e0cf !important;
        }
        .block-container {
            padding-top: 1.5rem !important;
            padding-bottom: 2rem !important;
            max-width: 1280px;
        }

        /* Headings & text */
        h1 {
            color: #14532d !important;
            font-weight: 700 !important;
            letter-spacing: -0.02em;
            font-size: 1.85rem !important;
            margin-bottom: 0.1rem !important;
        }
        h2, h3 {
            color: #166534 !important;
            font-weight: 600 !important;
        }
        p, label, span, div {
            color: #132a1c;
        }

        /* KPI cards */
        [data-testid="stMetric"] {
            background-color: #ffffff !important;
            border: 1px solid #d1e7d8 !important;
            border-top: 3px solid #15803d !important;
            border-radius: 8px !important;
            padding: 14px 18px !important;
            box-shadow: 0 1px 3px rgba(20, 83, 45, 0.06);
        }
        [data-testid="stMetricLabel"] * {
            color: #4b6b57 !important;
            font-size: 0.78rem !important;
            font-weight: 600 !important;
            text-transform: uppercase;
            letter-spacing: 0.04em;
        }
        [data-testid="stMetricValue"] * {
            color: #14532d !important;
            font-size: 1.65rem !important;
            font-weight: 700 !important;
        }

        /* Buttons */
        button[kind="primary"], [data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"] {
            background-color: #15803d !important;
            border: 1px solid #166534 !important;
            color: #ffffff !important;
            border-radius: 6px !important;
            font-weight: 600 !important;
        }
        button[kind="primary"] *, [data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"] * {
            color: #ffffff !important;
        }
        button[kind="primary"]:hover {
            background-color: #166534 !important;
        }
        button[kind="secondary"] {
            background-color: #ffffff !important;
            border: 1px solid #a7d4b8 !important;
            color: #14532d !important;
            border-radius: 6px !important;
            font-weight: 500 !important;
        }
        button[kind="secondary"] * {
            color: #14532d !important;
        }
        button[kind="secondary"]:hover {
            background-color: #eef7f1 !important;
            border-color: #15803d !important;
        }

        /* Inputs & dialogs */
        input, textarea, [data-baseweb="select"] > div {
            background-color: #ffffff !important;
            color: #132a1c !important;
            border-color: #bddcc8 !important;
            border-radius: 6px !important;
        }
        [data-testid="stDialog"] > div > div {
            background-color: #ffffff !important;
            border: 1px solid #c6e0cf !important;
            border-radius: 10px !important;
        }

        /* Tabs */
        button[data-baseweb="tab"] {
            font-weight: 500 !important;
            color: #4b6b57 !important;
            padding: 0.6rem 1rem !important;
        }
        button[data-baseweb="tab"][aria-selected="true"] {
            color: #14532d !important;
            border-bottom: 3px solid #15803d !important;
            font-weight: 700 !important;
        }

        /* Full-width readable Agent Log HTML table */
        .log-table-wrap {
            max-height: 460px;
            overflow-y: auto;
            border: 1px solid #c6e0cf;
            border-radius: 8px;
            background: #ffffff;
        }
        .log-table {
            width: 100%;
            border-collapse: collapse;
            font-size: 0.86rem;
        }
        .log-table thead th {
            position: sticky;
            top: 0;
            background-color: #14532d;
            color: #ffffff;
            text-align: left;
            padding: 10px 12px;
            font-weight: 600;
            font-size: 0.8rem;
            text-transform: uppercase;
            letter-spacing: 0.03em;
        }
        .log-table tbody td {
            padding: 9px 12px;
            border-bottom: 1px solid #e6f2ea;
            vertical-align: top;
            color: #132a1c;
            word-wrap: break-word;
            white-space: normal;
        }
        .log-table tbody tr:nth-child(even) {
            background-color: #f7fbf8;
        }
        .badge {
            display: inline-block;
            padding: 2px 8px;
            border-radius: 4px;
            font-size: 0.72rem;
            font-weight: 700;
            letter-spacing: 0.02em;
            color: #ffffff;
        }
        .badge-INFORM {background-color: #0369a1;}
        .badge-PROPOSE {background-color: #b45309;}
        .badge-ACCEPT {background-color: #15803d;}
        .badge-REJECT {background-color: #b91c1c;}

        hr {border-color: #d1e7d8 !important;}
    </style>
    """,
    unsafe_allow_html=True,
)


# ------------------------------------------------------------
# Modal Popup Dialogs
# ------------------------------------------------------------
@st.dialog("Add Lecture Room / Computer Lab")
def add_room_dialog():
    with st.form("dialog_add_room"):
        c1, c2 = st.columns(2)
        new_rid = c1.text_input("Room ID", placeholder="e.g., LH-104 or CL-203")
        new_type = c2.selectbox("Room Type", ["Lecture Hall", "Computer Lab", "Meeting Room", "Auditorium"])
        new_name = st.text_input("Room Name", placeholder="e.g., AI Computer Lab")

        c3, c4 = st.columns(2)
        new_cap = c3.number_input("Seats / Capacity", min_value=5, max_value=300, value=40)
        new_kwh = c4.number_input("Energy (kWh / hr)", min_value=0.5, max_value=30.0, value=4.5, step=0.5)

        new_eq = st.multiselect(
            "Equipment",
            ["Projector", "AC", "Whiteboard", "PCs", "Mic"],
            default=["Projector", "AC"],
        )

        if st.form_submit_button("Save Room", type="primary"):
            if not new_rid.strip() or not new_name.strip():
                st.warning("Please enter both Room ID and Room Name.")
            else:
                try:
                    eq_str = ",".join(new_eq) if new_eq else "Whiteboard"
                    add_room_ui(new_rid, new_name, new_type, new_cap, eq_str, new_kwh)
                    st.rerun()
                except sqlite3.IntegrityError:
                    st.error(f"Room ID {new_rid.strip().upper()} already exists.")


@st.dialog("Add New Booking Request")
def add_booking_dialog():
    with st.form("dialog_add_booking"):
        c1, c2 = st.columns(2)
        requester = c1.text_input("Lecturer / Club", value="Dr. Nimal")
        priority = c2.selectbox("Priority", ["Exam", "Lecture", "Lab", "Meeting"])
        title = st.text_input("Class / Event Name", value="Python Practical")

        c3, c4, c5, c6 = st.columns([1.2, 1, 1, 0.9])
        booking_date = c3.date_input("Date", value=date(2026, 12, 21))
        start_time = c4.time_input("Start Time", value=time(9, 0), step=timedelta(minutes=30))
        end_time = c5.time_input("End Time", value=time(11, 0), step=timedelta(minutes=30))
        students = c6.number_input("Students", min_value=5, max_value=300, value=25)

        c7, c8 = st.columns(2)
        rtype = c7.selectbox("Required Room Type", ["Any", "Lecture Hall", "Computer Lab", "Meeting Room", "Auditorium"])
        eq = c8.multiselect("Equipment", ["Projector", "AC", "Whiteboard", "PCs", "Mic"], default=["Projector"])

        if st.form_submit_button("Save Booking", type="primary"):
            if not requester.strip() or not title.strip():
                st.warning("Please enter both Lecturer/Club and Event Name.")
            elif end_time <= start_time:
                st.error("End Time must be later than Start Time.")
            else:
                time_label = f"{start_time.strftime('%H:%M')}-{end_time.strftime('%H:%M')}"
                slot_key = combine_date_slot(booking_date, time_label)
                add_request(requester.strip(), title.strip(), priority, students, slot_key, rtype, ",".join(eq) or "Whiteboard")
                st.rerun()


# ------------------------------------------------------------
# Initialize Database & Header
# ------------------------------------------------------------
init_db()
ensure_dates_in_requests()

st.title("Campus Resource Management System")
st.caption("")

# ------------------------------------------------------------
# Sidebar Controls
# ------------------------------------------------------------
with st.sidebar:
    st.subheader("System Controls")

    if st.button("Allocate Rooms", type="primary"):
        run_full_allocation()
        st.rerun()

    if st.button("Reset Sample Data"):
        reset_database()
        ensure_dates_in_requests()
        st.rerun()

    st.divider()
    st.subheader("Room Fault Simulation")
    st.caption("Simulate maintenance or failure to trigger automatic reallocation.")

    sidebar_rooms = get_rooms()
    if sidebar_rooms:
        room_id = st.selectbox("Select Room", [r["room_id"] for r in sidebar_rooms])
        room_obj = next(r for r in sidebar_rooms if r["room_id"] == room_id)

        if room_obj["is_available"]:
            if st.button(f"Simulate Fault: {room_id}"):
                moved = simulate_room_fault_and_reallocate(room_id)
                st.warning(f"{room_id} marked unavailable. Reallocated {len(moved)} booking(s).")
                st.rerun()
        else:
            st.error(f"{room_id} is currently unavailable.")
            if st.button(f"Restore Room: {room_id}"):
                set_room_availability(room_id, True)
                st.rerun()

# Load fresh data from SQLite
rooms = get_rooms()
requests = get_requests()
messages = get_messages()
stats = compute_metrics(rooms, requests, "MAS")

# ------------------------------------------------------------
# Summary KPI Row
# ------------------------------------------------------------
c1, c2, c3, c4 = st.columns(4)
c1.metric("Allocated", f"{stats['allocated']} / {stats['total_requests']}")
c2.metric("High Priority Served", f"{stats['high_served']} / {stats['high_total']}")
c3.metric("Room Utilization", f"{stats['avg_utilization_pct']}%")
c4.metric("Daily Energy Cost", f"Rs. {stats['energy_cost_lkr']:,.0f}")

if stats["allocated"] == 0 and requests:
    st.info("Click 'Allocate Rooms' in the sidebar to run the multi-agent allocation.")

# ------------------------------------------------------------
# Main Tabs
# ------------------------------------------------------------
tab_rooms, tab_sched, tab_log, tab_eval = st.tabs([
    "Rooms & Labs",
    "Bookings & Schedule",
    "Agent Log",
    "Evaluation (FIFO vs MAS)",
])

# --- TAB 1: Rooms & Labs + Date-based Timetable ---
with tab_rooms:
    h_col1, h_col2 = st.columns([4, 1])
    h_col1.subheader("Registered Rooms & Labs")
    h_col2.write("")
    if h_col2.button("Add Room / Lab", type="primary"):
        add_room_dialog()

    st.dataframe(
        pd.DataFrame([
            {
                "Room ID": r["room_id"],
                "Name": r["name"],
                "Type": r["room_type"],
                "Seats": r["capacity"],
                "Equipment": r["equipment"],
                "Energy (kWh/hr)": r["energy_kwh_per_hr"],
                "Status": "Available" if r["is_available"] else "Unavailable",
            }
            for r in rooms
        ]),
        hide_index=True,
    )

    if rooms:
        del_col1, del_col2 = st.columns([4, 1])
        room_to_delete = del_col1.selectbox(
            "Select room to remove",
            [r["room_id"] for r in rooms],
            label_visibility="collapsed",
            key="delete_room_select",
        )
        if del_col2.button("Delete Selected"):
            delete_room_ui(room_to_delete)
            st.warning(f"Deleted {room_to_delete}. Click 'Allocate Rooms' to reassign affected classes.")
            st.rerun()

    st.divider()
    available_dates = sorted({split_date_slot(r["time_slot"])[0] for r in requests}) or [DEFAULT_DATE]
    t_col1, t_col2 = st.columns([3, 1])
    t_col1.subheader("Room Occupancy Timetable")
    selected_date = t_col2.selectbox("Select Date", available_dates)

    # Dynamic sorted columns include all custom start-end time slots on the selected date
    date_slots = sorted({
        split_date_slot(r["time_slot"])[1]
        for r in requests
        if split_date_slot(r["time_slot"])[0] == selected_date and split_date_slot(r["time_slot"])[1]
    }) or TIME_SLOTS

    rows = []
    for room in rooms:
        row = {"Room": f"{room['room_id']} ({room['capacity']})"}
        for s in date_slots:
            if not room["is_available"]:
                row[s] = "FAULT"
            else:
                target_slot = f"{selected_date} | {s}"
                match = next(
                    (f"{req['req_id']} ({req['students']} st)"
                     for req in requests
                     if req["assigned_room"] == room["room_id"]
                     and req["time_slot"] == target_slot
                     and req["status"] == "Allocated"),
                    "-",
                )
                row[s] = match
        rows.append(row)
    st.dataframe(pd.DataFrame(rows), hide_index=True)

# --- TAB 2: Bookings & Final Schedule ---
with tab_sched:
    b_col1, b_col2 = st.columns([4, 1])
    b_col1.subheader("Booking Schedule")
    b_col2.write("")
    if b_col2.button("New Booking", type="primary"):
        add_booking_dialog()

    sched_rows = []
    for r in requests:
        d_str, t_str = split_date_slot(r["time_slot"])
        sched_rows.append({
            "ID": r["req_id"],
            "Event": r["title"],
            "Priority": r["priority"],
            "Students": r["students"],
            "Date": d_str,
            "Time": t_str,
            "Required": r["required_type"],
            "Assigned Room": r["assigned_room"] or "-",
            "Status": r["status"],
        })
    st.dataframe(pd.DataFrame(sched_rows), hide_index=True)

# --- TAB 3: Full-Width Readable Agent Log Table ---
with tab_log:
    st.subheader("Agent Conversation Log")
    msg_filter = st.radio(
        "Filter by message type:",
        ["All", "REJECT", "ACCEPT", "PROPOSE", "INFORM"],
        horizontal=True,
    )
    shown = [m for m in messages if msg_filter == "All" or m["performative"] == msg_filter]

    if not shown:
        st.info("No messages recorded yet. Click 'Allocate Rooms' in the sidebar to generate the agent log.")
    else:
        st.caption(f"Showing {len(shown)} of {len(messages)} message(s).")
        body_rows = []
        for m in shown:
            perf = html.escape(m["performative"])
            sender = html.escape(m["sender"].replace(" Agent", ""))
            receiver = html.escape(m["receiver"].replace(" Agent", ""))
            content = html.escape(m["content"])
            ts = html.escape(m["timestamp"])
            body_rows.append(
                f"<tr>"
                f"<td style='white-space:nowrap;'>{ts}</td>"
                f"<td><span class='badge badge-{perf}'>{perf}</span></td>"
                f"<td style='white-space:nowrap; font-weight:600;'>{sender}</td>"
                f"<td style='white-space:nowrap;'>{receiver}</td>"
                f"<td>{content}</td>"
                f"</tr>"
            )
        table_html = (
            "<div class='log-table-wrap'>"
            "<table class='log-table'>"
            "<thead><tr>"
            "<th>Time</th><th>Type</th><th>From</th><th>To</th><th>Message</th>"
            "</tr></thead>"
            f"<tbody>{''.join(body_rows)}</tbody>"
            "</table></div>"
        )
        st.markdown(table_html, unsafe_allow_html=True)

# --- TAB 4: Multi-Baseline Evaluation ---
with tab_eval:
    all_metrics = evaluate_all_policies(rooms, requests)
    fifo_m = all_metrics[0]
    best_m = all_metrics[2]
    mas_m = all_metrics[3]

    saved_kwh = fifo_m["total_energy_kwh"] - mas_m["total_energy_kwh"]
    saved_lkr = fifo_m["energy_cost_lkr"] - mas_m["energy_cost_lkr"]
    saved_pct = (saved_kwh / fifo_m["total_energy_kwh"] * 100) if fifo_m["total_energy_kwh"] > 0 else 0

    if saved_kwh > 0:
        st.success(
            f"vs. FIFO: {saved_pct:.1f}% less energy ({saved_kwh:.1f} kWh / Rs. {saved_lkr:,.0f} per day saved)  |  "
            f"Utilization: {fifo_m['avg_utilization_pct']}% -> {mas_m['avg_utilization_pct']}%  |  "
            f"High-priority: {fifo_m['high_served']}/{fifo_m['high_total']} -> {mas_m['high_served']}/{mas_m['high_total']} "
            f"(Best-Fit: {best_m['high_served']}/{best_m['high_total']})"
        )

    st.pyplot(make_all_policies_figure(all_metrics))

    st.subheader("Current Dataset Policy Comparison")
    st.dataframe(
        pd.DataFrame([
            {
                "Policy": m["policy"],
                "Allocated": f"{m['allocated']} / {m['total_requests']}",
                "High Priority": f"{m['high_served']} / {m['high_total']}",
                "Avg Utilization": f"{m['avg_utilization_pct']}%",
                "Daily Energy": f"{m['total_energy_kwh']} kWh",
                "Daily Cost": f"Rs. {m['energy_cost_lkr']:,.0f}",
            }
            for m in all_metrics
        ]),
        hide_index=True,
    )

    with st.expander("View Randomized Multi-Trial Average (4 Workloads x 14 Requests)"):
        rand_metrics = evaluate_random_datasets(rooms, num_trials=4, seed=42, num_requests=14)
        st.dataframe(
            pd.DataFrame([
                {
                    "Policy": m["policy"],
                    "Avg Allocated": f"{m['avg_allocated']} / {m['avg_total']}",
                    "High Priority %": f"{m['avg_high_pct']}%",
                    "Avg Utilization": f"{m['avg_utilization_pct']}%",
                    "Avg Energy": f"{m['avg_energy_kwh']} kWh",
                    "Avg Cost": f"Rs. {m['avg_cost_lkr']:,.0f}",
                }
                for m in rand_metrics
            ]),
            hide_index=True,
        )