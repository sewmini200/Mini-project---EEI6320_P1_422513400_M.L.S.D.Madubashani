from database import PRIORITY_WEIGHTS, log_message


def parse_time_slot(raw_slot):
    """
    Parse 'YYYY-MM-DD | HH:MM-HH:MM' or 'HH:MM-HH:MM' into
    (date_str, start_minutes, end_minutes, time_label).
    """
    if not raw_slot:
        return "", None, None, ""
    if "|" in raw_slot:
        date_str, time_part = raw_slot.split("|", 1)
        date_str = date_str.strip()
        time_part = time_part.strip()
    else:
        date_str = ""
        time_part = raw_slot.strip()

    try:
        start_str, end_str = time_part.split("-", 1)
        sh, sm = [int(x) for x in start_str.strip().split(":")]
        eh, em = [int(x) for x in end_str.strip().split(":")]
        return date_str, (sh * 60 + sm), (eh * 60 + em), f"{sh:02d}:{sm:02d}-{eh:02d}:{em:02d}"
    except (ValueError, AttributeError):
        return date_str, None, None, time_part


def get_slot_duration_hours(raw_slot, default_hours=2.0):
    """Return slot duration in hours (e.g., '09:00-10:30' -> 1.5)."""
    _, start_m, end_m, _ = parse_time_slot(raw_slot)
    if start_m is None or end_m is None or end_m <= start_m:
        return default_hours
    return (end_m - start_m) / 60.0


def slots_overlap(slot_a, slot_b):
    """Return True if two slots fall on the same date and their time intervals overlap."""
    date_a, start_a, end_a, label_a = parse_time_slot(slot_a)
    date_b, start_b, end_b, label_b = parse_time_slot(slot_b)
    if date_a != date_b:
        return False
    if start_a is None or start_b is None:
        return label_a == label_b
    return start_a < end_b and start_b < end_a


def parse_equipment(eq_str):
    """Convert a comma-separated equipment string (e.g., 'PCs,Projector,AC') into a lowercase set."""
    if not eq_str:
        return set()
    return {item.strip().lower() for item in eq_str.split(",") if item.strip()}


def check_equipment(room, required_eq_str):
    """Verify whether the room provides all required equipment items."""
    available = parse_equipment(room["equipment"])
    required = parse_equipment(required_eq_str)
    missing = sorted(required - available)
    return (len(missing) == 0), missing


def calculate_utility(req, room):
    """
    Calculate a numerical desirability score for assigning a request to a room:
      Utility = (PriorityWeight * 10) + (20 * Utilization) + TypeBonus
                - (15 * SeatWaste) - (1.5 * Energy_kWh_per_hr)
    """
    priority_score = PRIORITY_WEIGHTS.get(req["priority"], 1) * 10
    utilization = min(req["students"] / max(room["capacity"], 1), 1.0)
    seat_waste = 1.0 - utilization
    energy_penalty = room["energy_kwh_per_hr"] * 1.5
    type_bonus = 6.0 if (req["required_type"] != "Any" and room["room_type"] == req["required_type"]) else 0.0

    return round(priority_score + (utilization * 20.0) + type_bonus - (seat_waste * 15.0) - energy_penalty, 2)


# ------------------------------------------------------------
# AGENT 1: Booking Coordinator Agent
# ------------------------------------------------------------
class BookingCoordinatorAgent:
    """
    Role:
      - Ranks pending booking requests by priority (Exam > Lecture > Lab > Meeting)
      - Selects candidate rooms and sends PROPOSE messages to the Allocator agent
    """

    name = "Booking Coordinator Agent"

    def __init__(self, logger=log_message):
        self.logger = logger

    def prioritize_requests(self, requests):
        """Sort requests by highest priority, then largest group size, then request ID."""
        return sorted(
            requests,
            key=lambda r: (
                -PRIORITY_WEIGHTS.get(r["priority"], 1),
                -int(r["students"]),
                r["req_id"],
            ),
        )

    def announce_request(self, req):
        self.logger(
            self.name,
            "All Agents",
            "INFORM",
            f"[{req['req_id']}] {req['title']} | Priority: {req['priority']} | "
            f"{req['students']} students | Slot: {req['time_slot']} | "
            f"Type: {req['required_type']} | Needs: {req['required_equipment']}",
        )

    def propose_room(self, req, rooms, tried_room_ids):
        """
        Select the next untried candidate room, preferring matching room type
        and main (larger) halls first — mirroring a typical booking office clerk.
        """
        candidates = [r for r in rooms if r["room_id"] not in tried_room_ids]
        if not candidates:
            return None

        # Prefer matching type, then larger/standard halls first
        def sort_key(room):
            type_match = 0 if (req["required_type"] == "Any" or room["room_type"] == req["required_type"]) else 1
            return (type_match, -room["capacity"], room["room_id"])

        chosen = sorted(candidates, key=sort_key)[0]
        self.logger(
            self.name,
            "Lab Equipment Allocator Agent",
            "PROPOSE",
            f"[{req['req_id']}] Assign {chosen['room_id']} ({chosen['name']}, "
            f"{chosen['capacity']} seats, {chosen['energy_kwh_per_hr']} kWh/hr) for {req['time_slot']}?",
        )
        return chosen


# ------------------------------------------------------------
# AGENT 2: Lab Equipment Allocator Agent
# ------------------------------------------------------------
class LabEquipmentAllocatorAgent:
    """
    Role:
      - Enforces hard constraints: availability (no fault/maintenance), time-slot
        clashes, room type, seat capacity, and required equipment.
      - Replies with ACCEPT or REJECT (including the failure reason).
    """

    name = "Lab Equipment Allocator Agent"

    def __init__(self, logger=log_message):
        self.logger = logger

    def is_feasible(self, req, room, existing_allocations):
        """Check hard constraints for assigning req to room. Returns (is_ok, reason)."""
        if not room["is_available"]:
            return False, f"{room['room_id']} is unavailable (maintenance/fault)"

        # Time slot interval-overlap clash check (same room, same date, overlapping minutes)
        for (alloc_room_id, alloc_slot), alloc_req_id in existing_allocations.items():
            if alloc_room_id == room["room_id"] and slots_overlap(alloc_slot, req["time_slot"]):
                return False, f"{room['room_id']} overlaps existing booking {alloc_req_id} ({alloc_slot})"

        # Room type check
        if req["required_type"] != "Any" and room["room_type"] != req["required_type"]:
            return False, f"{room['room_id']} is a {room['room_type']}, need {req['required_type']}"

        # Capacity check
        if room["capacity"] < int(req["students"]):
            return False, f"{room['room_id']} capacity too low ({room['capacity']} < {req['students']} students)"

        # Equipment check
        eq_ok, missing = check_equipment(room, req["required_equipment"])
        if not eq_ok:
            return False, f"{room['room_id']} missing equipment: {', '.join(missing)}"

        return True, "All room, capacity, and equipment checks passed"

    def evaluate_proposal(self, req, room, existing_allocations):
        ok, reason = self.is_feasible(req, room, existing_allocations)
        if ok:
            self.logger(
                self.name,
                "Energy Optimizer Agent",
                "ACCEPT",
                f"[{req['req_id']}] {room['room_id']} passed hard checks ({reason}). Forwarding for energy review.",
            )
        else:
            self.logger(
                self.name,
                "Booking Coordinator Agent",
                "REJECT",
                f"[{req['req_id']}] Rejected {room['room_id']} — {reason}.",
            )
        return ok, reason


# ------------------------------------------------------------
# AGENT 3: Energy Optimizer Agent
# ------------------------------------------------------------
class EnergyOptimizerAgent:
    """
    Role:
      - Evaluates seat utilization (against min_utilization_pct), energy cost (kWh/hr),
        and overall utility score for each proposed room.
      - Rejects under-utilized or lower-utility rooms when a higher-utility,
        lower-energy feasible alternative exists, counter-proposing that room.
    """

    name = "Energy Optimizer Agent"

    def __init__(self, logger=log_message, min_utilization_pct=60.0):
        self.logger = logger
        self.min_utilization_pct = min_utilization_pct

    def evaluate_energy(self, req, proposed_room, all_rooms, existing_allocations, allocator_agent):
        """
        Evaluate whether the proposed room meets utilization and energy-utility goals.
        Returns (approved: bool, counter_room_id: str | None, message: str).
        """
        students = int(req["students"])
        util_pct = (students / max(proposed_room["capacity"], 1)) * 100.0
        current_utility = calculate_utility(req, proposed_room)

        # Find feasible alternatives that improve utility or fix under-utilization with lower energy
        better_options = []
        for room in all_rooms:
            if room["room_id"] == proposed_room["room_id"]:
                continue
            ok, _ = allocator_agent.is_feasible(req, room, existing_allocations)
            if not ok:
                continue

            alt_utility = calculate_utility(req, room)
            lower_energy = room["energy_kwh_per_hr"] < proposed_room["energy_kwh_per_hr"]
            if lower_energy and (util_pct < self.min_utilization_pct or alt_utility > current_utility):
                better_options.append((alt_utility, room))

        # Reject and counter-propose the highest-utility greener option
        if better_options:
            better_options.sort(key=lambda pair: (-pair[0], pair[1]["energy_kwh_per_hr"]))
            best_utility, best_alt = better_options[0]
            alt_util = (students / max(best_alt["capacity"], 1)) * 100.0
            energy_saved = round(proposed_room["energy_kwh_per_hr"] - best_alt["energy_kwh_per_hr"], 2)

            reason_tag = (
                f"below {self.min_utilization_pct:.0f}% target"
                if util_pct < self.min_utilization_pct
                else "higher utility greener room available"
            )
            msg = (
                f"[{req['req_id']}] {proposed_room['room_id']} uses {proposed_room['energy_kwh_per_hr']} kWh/hr "
                f"({util_pct:.0f}% full, utility={current_utility}, {reason_tag}). "
                f"Counter-PROPOSE {best_alt['room_id']} ({best_alt['energy_kwh_per_hr']} kWh/hr, "
                f"{alt_util:.0f}% full, utility={best_utility}) — saves {energy_saved} kWh/hr!"
            )
            self.logger(self.name, "Booking Coordinator Agent", "REJECT", msg)
            return False, best_alt["room_id"], msg

        # Approved — satisfies utilization threshold and has the best available utility
        msg = (
            f"[{req['req_id']}] Approved {proposed_room['room_id']} "
            f"({proposed_room['energy_kwh_per_hr']} kWh/hr, {util_pct:.0f}% utilization, "
            f"utility={current_utility})."
        )
        self.logger(self.name, "Booking Coordinator Agent", "ACCEPT", msg)
        return True, None, msg


if __name__ == "__main__":
    # Quick standalone test using the SQLite sample dataset
    from database import get_rooms, get_requests

    rooms = get_rooms()
    requests = get_requests()

    def print_log(sender, receiver, perf, content):
        print(f"[{perf}] {sender} -> {receiver}: {content}")

    coordinator = BookingCoordinatorAgent(logger=print_log)
    allocator = LabEquipmentAllocatorAgent(logger=print_log)
    energy = EnergyOptimizerAgent(logger=print_log)

    sample_req = coordinator.prioritize_requests(requests)[0]
    coordinator.announce_request(sample_req)
    room = coordinator.propose_room(sample_req, rooms, tried_room_ids=set())
    ok, _ = allocator.evaluate_proposal(sample_req, room, existing_allocations={})
    if ok:
        energy.evaluate_energy(sample_req, room, rooms, existing_allocations={}, allocator_agent=allocator)