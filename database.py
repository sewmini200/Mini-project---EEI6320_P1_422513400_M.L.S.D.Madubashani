import os
import sqlite3
from datetime import datetime

# SQLite database file stored inside this project folder
DB_PATH = os.path.join(os.path.dirname(__file__), "campus.db")

# Priority order (Exam has the highest weight)
PRIORITY_WEIGHTS = {
    "Exam": 10,
    "Lecture": 7,
    "Lab": 6,
    "Meeting": 2,
}


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # Access columns by name like a dictionary
    return conn


def init_db():
    """Create database tables and load sample data if empty."""
    conn = get_connection()
    cur = conn.cursor()

    # 1. Campus rooms & labs table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS rooms (
            room_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            room_type TEXT NOT NULL,
            capacity INTEGER NOT NULL,
            equipment TEXT NOT NULL,
            energy_kwh_per_hr REAL NOT NULL,
            is_available INTEGER NOT NULL DEFAULT 1
        )
    """)

    # 2. Booking requests table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS requests (
            req_id TEXT PRIMARY KEY,
            requester TEXT NOT NULL,
            title TEXT NOT NULL,
            priority TEXT NOT NULL,
            students INTEGER NOT NULL,
            time_slot TEXT NOT NULL,
            required_type TEXT NOT NULL,
            required_equipment TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending',
            assigned_room TEXT,
            reason TEXT
        )
    """)

    # 3. Agent communication / audit log table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            sender TEXT NOT NULL,
            receiver TEXT NOT NULL,
            performative TEXT NOT NULL,
            content TEXT NOT NULL
        )
    """)

    conn.commit()

    # Seed sample dataset if rooms table is empty
    cur.execute("SELECT COUNT(*) FROM rooms")
    if cur.fetchone()[0] == 0:
        seed_sample_data(conn)

    conn.close()


def seed_sample_data(conn):
    """Load a realistic simulated campus dataset for demos and evaluation."""
    rooms = [
        ("AUD-1", "Main Auditorium", "Auditorium", 120, "Projector,AC,Mic", 12.0, 1),
        ("LH-101", "Large Lecture Hall", "Lecture Hall", 80, "Projector,AC,Whiteboard", 7.5, 1),
        ("LH-102", "Medium Lecture Hall", "Lecture Hall", 50, "Projector,AC,Whiteboard", 4.8, 1),
        ("LH-103", "Smart Lecture Room", "Lecture Hall", 35, "Projector,Whiteboard", 2.6, 1),
        ("CL-201", "Big Computer Lab", "Computer Lab", 50, "PCs,Projector,AC", 9.5, 1),
        ("CL-202", "Standard Computer Lab", "Computer Lab", 30, "PCs,Projector,AC", 5.8, 1),
        ("MR-301", "Seminar Room A", "Meeting Room", 20, "Projector,Whiteboard", 1.8, 1),
        ("MR-302", "Study Room B", "Meeting Room", 15, "Whiteboard", 1.0, 1),
    ]

    # Mixed arrival order to test priority scheduling against FIFO
    requests = [
        ("REQ-01", "Student Union", "Club Committee Meeting", "Meeting", 12, "08:00-10:00", "Any", "Whiteboard"),
        ("REQ-02", "Batch Rep", "Peer Study Group", "Meeting", 16, "10:00-12:00", "Any", "Projector"),
        ("REQ-03", "Dr. Perera", "AI Lecture (EEI6320)", "Lecture", 45, "08:00-10:00", "Lecture Hall", "Projector"),
        ("REQ-04", "Ms. Silva", "Python Lab Practical", "Lab", 28, "10:00-12:00", "Computer Lab", "PCs,Projector"),
        ("REQ-05", "Exam Branch", "Mid-Semester Exam", "Exam", 70, "08:00-10:00", "Lecture Hall", "Projector,AC"),
        ("REQ-06", "Music Society", "Event Planning Meet", "Meeting", 14, "13:00-15:00", "Any", "Whiteboard"),
        ("REQ-07", "Dr. Fernando", "Database Lab Exam", "Exam", 45, "10:00-12:00", "Computer Lab", "PCs,Projector"),
        ("REQ-08", "Mr. Jayasinghe", "Software Eng Lecture", "Lecture", 32, "13:00-15:00", "Lecture Hall", "Projector"),
        ("REQ-09", "Robotics Club", "Demo Rehearsal", "Meeting", 18, "10:00-12:00", "Any", "Projector"),
        ("REQ-10", "Dr. Kumara", "Networks Viva Session", "Exam", 20, "13:00-15:00", "Any", "Projector"),
        ("REQ-11", "Ms. Dias", "Embedded Lab Session", "Lab", 25, "15:00-17:00", "Computer Lab", "PCs,Projector"),
        ("REQ-12", "Dean's Office", "Annual Orientation", "Lecture", 100, "15:00-17:00", "Any", "Projector,AC,Mic"),
    ]

    cur = conn.cursor()
    cur.executemany(
        "INSERT INTO rooms VALUES (?, ?, ?, ?, ?, ?, ?)",
        rooms,
    )
    cur.executemany(
        """
        INSERT INTO requests (
            req_id, requester, title, priority, students,
            time_slot, required_type, required_equipment
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        requests,
    )
    conn.commit()


def reset_database():
    """Reset all tables and reload the default sample dataset."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("DROP TABLE IF EXISTS messages")
    cur.execute("DROP TABLE IF EXISTS requests")
    cur.execute("DROP TABLE IF EXISTS rooms")
    conn.commit()
    conn.close()
    init_db()


def get_rooms():
    conn = get_connection()
    rows = conn.execute("SELECT * FROM rooms ORDER BY capacity ASC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_requests():
    conn = get_connection()
    rows = conn.execute("SELECT * FROM requests ORDER BY req_id ASC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_messages():
    conn = get_connection()
    rows = conn.execute("SELECT * FROM messages ORDER BY id ASC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def clear_messages():
    conn = get_connection()
    conn.execute("DELETE FROM messages")
    conn.commit()
    conn.close()


def log_message(sender, receiver, performative, content):
    """Save agent messages (INFORM, PROPOSE, ACCEPT, REJECT) to SQLite."""
    conn = get_connection()
    timestamp = datetime.now().strftime("%H:%M:%S")
    conn.execute(
        "INSERT INTO messages (timestamp, sender, receiver, performative, content) VALUES (?, ?, ?, ?, ?)",
        (timestamp, sender, receiver, performative, content),
    )
    conn.commit()
    conn.close()


def update_request_allocation(req_id, status, assigned_room=None, reason=""):
    conn = get_connection()
    conn.execute(
        "UPDATE requests SET status = ?, assigned_room = ?, reason = ? WHERE req_id = ?",
        (status, assigned_room, reason, req_id),
    )
    conn.commit()
    conn.close()


def reset_allocations():
    """Clear allocation results and logs while keeping rooms and requests."""
    conn = get_connection()
    conn.execute("UPDATE requests SET status = 'Pending', assigned_room = NULL, reason = ''")
    conn.execute("DELETE FROM messages")
    conn.commit()
    conn.close()


def set_room_availability(room_id, is_available):
    """Toggle room availability to simulate faults or maintenance (1 = available, 0 = fault)."""
    conn = get_connection()
    conn.execute(
        "UPDATE rooms SET is_available = ? WHERE room_id = ?",
        (1 if is_available else 0, room_id),
    )
    conn.commit()
    conn.close()


def add_request(requester, title, priority, students, time_slot, required_type, required_equipment):
    """Insert a new booking request submitted from the Streamlit UI."""
    conn = get_connection()
    rows = conn.execute("SELECT req_id FROM requests").fetchall()
    existing_nums = []
    for r in rows:
        try:
            existing_nums.append(int(r["req_id"].split("-")[1]))
        except (IndexError, ValueError):
            pass
    next_num = max(existing_nums, default=0) + 1
    req_id = f"REQ-{next_num:02d}"

    conn.execute(
        """
        INSERT INTO requests (
            req_id, requester, title, priority, students,
            time_slot, required_type, required_equipment, status, assigned_room, reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Pending', NULL, '')
        """,
        (req_id, requester, title, priority, int(students), time_slot, required_type, required_equipment),
    )
    conn.commit()
    conn.close()
    return req_id


if __name__ == "__main__":
    reset_database()
    rooms = get_rooms()
    requests = get_requests()
    print(f"Database created at: {DB_PATH}")
    print(f"Rooms loaded: {len(rooms)}")
    print(f"Requests loaded: {len(requests)}")
    for r in rooms:
        print(f"  - {r['room_id']}: {r['name']} ({r['capacity']} seats, {r['energy_kwh_per_hr']} kWh/hr)")