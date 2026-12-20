from typing import Optional, TypedDict
from langgraph.graph import StateGraph, START, END

from agents import (
    BookingCoordinatorAgent,
    LabEquipmentAllocatorAgent,
    EnergyOptimizerAgent,
    calculate_utility,
)
from database import (
    init_db,
    get_rooms,
    get_requests,
    clear_messages,
    log_message,
    update_request_allocation,
    reset_allocations,
    set_room_availability,
)


# Shared state passed across all LangGraph workflow nodes
class AllocationState(TypedDict):
    req: dict
    rooms: list
    existing_allocations: dict
    tried_rooms: list
    proposed_room: Optional[dict]
    counter_room_id: Optional[str]
    allocator_ok: bool
    energy_ok: bool
    status: str
    final_room: Optional[str]
    reason: str
    iterations: int
    max_iterations: int


def build_allocation_graph(logger=log_message, min_utilization_pct=60.0):
    """Build and compile the LangGraph multi-agent workflow."""
    coordinator = BookingCoordinatorAgent(logger=logger)
    allocator = LabEquipmentAllocatorAgent(logger=logger)
    energy_opt = EnergyOptimizerAgent(logger=logger, min_utilization_pct=min_utilization_pct)

    # NODE 1: Coordinator proposes a room (or accepts Energy Optimizer's counter-proposal)
    def coordinator_node(state: AllocationState):
        iterations = state["iterations"] + 1
        if iterations > state["max_iterations"]:
            return {
                "proposed_room": None,
                "iterations": iterations,
                "reason": "Max negotiation iterations reached",
            }

        req = state["req"]
        rooms = state["rooms"]
        tried = list(state["tried_rooms"])
        counter_id = state["counter_room_id"]

        # If Energy Optimizer sent a counter-proposal, try that room next!
        if counter_id and counter_id not in tried:
            counter_room = next((r for r in rooms if r["room_id"] == counter_id), None)
            if counter_room is not None:
                logger(
                    coordinator.name,
                    allocator.name,
                    "PROPOSE",
                    f"[{req['req_id']}] Negotiation accepted — proposing greener room "
                    f"{counter_room['room_id']} ({counter_room['energy_kwh_per_hr']} kWh/hr)!",
                )
                return {
                    "proposed_room": counter_room,
                    "tried_rooms": tried + [counter_room["room_id"]],
                    "counter_room_id": None,
                    "iterations": iterations,
                }

        # Otherwise choose next untried room
        chosen = coordinator.propose_room(req, rooms, set(tried))
        if chosen is None:
            return {
                "proposed_room": None,
                "counter_room_id": None,
                "iterations": iterations,
                "reason": "No feasible room available for this slot/requirements",
            }

        return {
            "proposed_room": chosen,
            "tried_rooms": tried + [chosen["room_id"]],
            "counter_room_id": None,
            "iterations": iterations,
        }

    # NODE 2: Lab Equipment Allocator checks hard constraints
    def allocator_node(state: AllocationState):
        ok, reason = allocator.evaluate_proposal(
            state["req"],
            state["proposed_room"],
            state["existing_allocations"],
        )
        return {"allocator_ok": ok, "reason": reason}

    # NODE 3: Energy Optimizer checks energy waste & negotiates greener room
    def energy_node(state: AllocationState):
        approved, counter_id, msg = energy_opt.evaluate_energy(
            state["req"],
            state["proposed_room"],
            state["rooms"],
            state["existing_allocations"],
            allocator,
        )
        return {
            "energy_ok": approved,
            "counter_room_id": counter_id,
            "reason": msg,
        }

    # NODE 4: Finalize allocation result
    def finalize_node(state: AllocationState):
        if state["proposed_room"] is not None and state["allocator_ok"] and state["energy_ok"]:
            room = state["proposed_room"]
            util_pct = (int(state["req"]["students"]) / max(room["capacity"], 1)) * 100.0
            score = calculate_utility(state["req"], room)
            reason = f"Assigned {room['room_id']} ({util_pct:.0f}% full, {room['energy_kwh_per_hr']} kWh/hr, utility={score})"
            return {
                "status": "Allocated",
                "final_room": room["room_id"],
                "reason": reason,
            }
        return {
            "status": "Deferred",
            "final_room": None,
            "reason": state["reason"] or "Could not find a suitable room",
        }

    # Conditional routing functions
    def route_after_coordinator(state: AllocationState):
        if state["proposed_room"] is None:
            return "finalize"
        return "allocator"

    def route_after_allocator(state: AllocationState):
        if state["allocator_ok"]:
            return "energy_optimizer"
        return "coordinator"  # retry another room

    def route_after_energy(state: AllocationState):
        if state["energy_ok"]:
            return "finalize"
        return "coordinator"  # negotiate counter-proposal

    # Build LangGraph
    builder = StateGraph(AllocationState)
    builder.add_node("coordinator", coordinator_node)
    builder.add_node("allocator", allocator_node)
    builder.add_node("energy_optimizer", energy_node)
    builder.add_node("finalize", finalize_node)

    builder.add_edge(START, "coordinator")
    builder.add_conditional_edges(
        "coordinator",
        route_after_coordinator,
        {"allocator": "allocator", "finalize": "finalize"},
    )
    builder.add_conditional_edges(
        "allocator",
        route_after_allocator,
        {"energy_optimizer": "energy_optimizer", "coordinator": "coordinator"},
    )
    builder.add_conditional_edges(
        "energy_optimizer",
        route_after_energy,
        {"finalize": "finalize", "coordinator": "coordinator"},
    )
    builder.add_edge("finalize", END)

    return builder.compile()


def get_mermaid_diagram():
    """Return an auto-generated Mermaid diagram of the LangGraph workflow."""
    graph = build_allocation_graph(logger=lambda *args: None)
    return graph.get_graph().draw_mermaid()


def run_mas_simulation(rooms, requests, logger=lambda *args: None):
    """
    Run the 3-agent LangGraph workflow purely in memory (without modifying SQLite).
    Returns (updated_requests_list, allocations_dict).
    """
    coordinator = BookingCoordinatorAgent(logger=logger)
    graph = build_allocation_graph(logger=logger)

    prioritized = coordinator.prioritize_requests(requests)
    existing_allocations = {}
    results = []

    for req in prioritized:
        coordinator.announce_request(req)
        initial_state: AllocationState = {
            "req": req,
            "rooms": rooms,
            "existing_allocations": existing_allocations,
            "tried_rooms": [],
            "proposed_room": None,
            "counter_room_id": None,
            "allocator_ok": False,
            "energy_ok": False,
            "status": "Pending",
            "final_room": None,
            "reason": "",
            "iterations": 0,
            "max_iterations": max(len(rooms) * 2, 12),
        }
        final_state = graph.invoke(initial_state, config={"recursion_limit": 60})

        updated = dict(req)
        updated["status"] = final_state["status"]
        updated["assigned_room"] = final_state["final_room"]
        updated["reason"] = final_state["reason"]
        results.append(updated)

        if final_state["final_room"]:
            existing_allocations[(final_state["final_room"], req["time_slot"])] = req["req_id"]

    return results, existing_allocations


def run_full_allocation():
    """Execute the 3-agent LangGraph workflow for all requests in SQLite."""
    init_db()
    reset_allocations()
    clear_messages()

    rooms = get_rooms()
    requests = get_requests()

    log_message(
        "System",
        "All Agents",
        "INFORM",
        f"Starting Multi-Agent Allocation for {len(requests)} requests across {len(rooms)} campus resources.",
    )

    results, _ = run_mas_simulation(rooms, requests, logger=log_message)
    for res in results:
        update_request_allocation(
            res["req_id"],
            res["status"],
            res["assigned_room"],
            res["reason"],
        )

    allocated_count = sum(1 for r in results if r["status"] == "Allocated")
    deferred_count = sum(1 for r in results if r["status"] == "Deferred")
    log_message(
        "System",
        "All Agents",
        "INFORM",
        f"Allocation complete! Allocated: {allocated_count}, Deferred: {deferred_count}.",
    )
    return results


def simulate_room_fault_and_reallocate(room_id):
    """
    Dynamic disruption adaptation demo:
    Mark a room unavailable and automatically reallocate its affected bookings
    to remaining feasible rooms through the LangGraph workflow.
    """
    init_db()
    set_room_availability(room_id, False)

    rooms = get_rooms()
    requests = get_requests()

    affected = [r for r in requests if r["assigned_room"] == room_id and r["status"] == "Allocated"]
    log_message(
        "System",
        "All Agents",
        "INFORM",
        f"ALERT: Resource {room_id} reported FAULT/MAINTENANCE! Affected bookings: {len(affected)}.",
    )

    if not affected:
        return []

    # Build map of still-valid bookings
    existing_allocations = {
        (r["assigned_room"], r["time_slot"]): r["req_id"]
        for r in requests
        if r["status"] == "Allocated" and r["assigned_room"] and r["assigned_room"] != room_id
    }

    coordinator = BookingCoordinatorAgent(logger=log_message)
    graph = build_allocation_graph(logger=log_message)

    reallocated_results = []
    for req in coordinator.prioritize_requests(affected):
        coordinator.announce_request(req)
        initial_state: AllocationState = {
            "req": req,
            "rooms": rooms,
            "existing_allocations": existing_allocations,
            "tried_rooms": [],
            "proposed_room": None,
            "counter_room_id": None,
            "allocator_ok": False,
            "energy_ok": False,
            "status": "Pending",
            "final_room": None,
            "reason": "",
            "iterations": 0,
            "max_iterations": max(len(rooms) * 2, 12),
        }
        final_state = graph.invoke(initial_state, config={"recursion_limit": 60})

        update_request_allocation(
            req["req_id"],
            final_state["status"],
            final_state["final_room"],
            f"[Reallocated after {room_id} fault] {final_state['reason']}",
        )
        if final_state["final_room"]:
            existing_allocations[(final_state["final_room"], req["time_slot"])] = req["req_id"]
        reallocated_results.append(final_state)

    return reallocated_results


if __name__ == "__main__":
    results = run_full_allocation()
    print("\n=== ALLOCATION SUMMARY ===")
    for r in sorted(results, key=lambda x: x["req_id"]):
        print(f"{r['req_id']} ({r['priority']:7s}, {r['students']:3d} st, {r['time_slot']}) -> "
              f"{r['status']:9s} | {r['assigned_room'] or 'NONE':6s} | {r['reason']}")
    print("\n=== MERMAID DIAGRAM ===")
    print(get_mermaid_diagram())