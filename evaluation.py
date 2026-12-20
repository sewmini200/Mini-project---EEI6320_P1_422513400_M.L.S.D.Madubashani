import random

import matplotlib.pyplot as plt
from agents import LabEquipmentAllocatorAgent, BookingCoordinatorAgent, get_slot_duration_hours
from database import init_db, get_rooms, get_requests
from workflow import run_mas_simulation

SLOT_HOURS = 2.0        # Each standardized slot (e.g., 08:00-10:00) lasts 2 hours
ENERGY_RATE_LKR = 65.0  # Assumed institutional electricity tariff: LKR 65 per kWh


def _run_greedy_policy(rooms, requests, ordered_requests, room_sort_key):
    """Run a single-pass deterministic allocation policy with no energy negotiation."""
    allocator = LabEquipmentAllocatorAgent(logger=lambda *args: None)
    existing_allocations = {}
    results = []

    for req in ordered_requests:
        assigned = None
        for room in sorted(rooms, key=lambda rm: room_sort_key(req, rm)):
            ok, _ = allocator.is_feasible(req, room, existing_allocations)
            if ok:
                assigned = room
                break

        updated = dict(req)
        if assigned:
            updated["status"] = "Allocated"
            updated["assigned_room"] = assigned["room_id"]
            existing_allocations[(assigned["room_id"], req["time_slot"])] = req["req_id"]
        else:
            updated["status"] = "Deferred"
            updated["assigned_room"] = None
        results.append(updated)

    return results


def _main_hall_first_key(req, room):
    type_match = 0 if (req["required_type"] == "Any" or room["room_type"] == req["required_type"]) else 1
    return (type_match, -room["capacity"], room["room_id"])


def _best_fit_key(req, room):
    type_match = 0 if (req["required_type"] == "Any" or room["room_type"] == req["required_type"]) else 1
    return (type_match, room["capacity"], room["energy_kwh_per_hr"], room["room_id"])


def run_fifo_baseline(rooms, requests):
    """Baseline 1 (FIFO): Arrival order, main/larger feasible halls first, no energy negotiation."""
    ordered = sorted(requests, key=lambda r: r["req_id"])
    return _run_greedy_policy(rooms, requests, ordered, _main_hall_first_key)


def run_priority_only_baseline(rooms, requests):
    """Baseline 2 (Priority-Only): Priority order, main/larger halls first, no energy negotiation."""
    coordinator = BookingCoordinatorAgent(logger=lambda *args: None)
    ordered = coordinator.prioritize_requests(requests)
    return _run_greedy_policy(rooms, requests, ordered, _main_hall_first_key)


def run_best_fit_baseline(rooms, requests):
    """Baseline 3 (Best-Fit): Arrival order, smallest feasible room first, no priority sorting."""
    ordered = sorted(requests, key=lambda r: r["req_id"])
    return _run_greedy_policy(rooms, requests, ordered, _best_fit_key)


def compute_metrics(rooms, results, label):
    """Calculate room utilization %, daily energy consumption (kWh), cost (LKR), and priority fulfillment."""
    room_map = {r["room_id"]: r for r in rooms}
    allocated = [r for r in results if r["status"] == "Allocated" and r["assigned_room"]]
    deferred = [r for r in results if r["status"] != "Allocated"]

    high_total = sum(1 for r in results if r["priority"] in ("Exam", "Lecture"))
    high_served = sum(1 for r in allocated if r["priority"] in ("Exam", "Lecture"))

    util_values = []
    total_kwh = 0.0
    for r in allocated:
        room = room_map[r["assigned_room"]]
        util_values.append((int(r["students"]) / max(room["capacity"], 1)) * 100.0)
        total_kwh += room["energy_kwh_per_hr"] * get_slot_duration_hours(r["time_slot"], SLOT_HOURS)

    avg_util = sum(util_values) / len(util_values) if util_values else 0.0
    energy_cost_lkr = total_kwh * ENERGY_RATE_LKR

    return {
        "policy": label,
        "total_requests": len(results),
        "allocated": len(allocated),
        "deferred": len(deferred),
        "high_served": high_served,
        "high_total": high_total,
        "avg_utilization_pct": round(avg_util, 1),
        "total_energy_kwh": round(total_kwh, 2),
        "energy_cost_lkr": round(energy_cost_lkr, 2),
    }


def evaluate_policies(rooms=None, requests=None):
    """Evaluate FIFO baseline vs. 3-Agent MAS and return (fifo_m, mas_m, fifo_res, mas_res)."""
    if rooms is None or requests is None:
        init_db()
        rooms = get_rooms()
        requests = get_requests()

    fifo_results = run_fifo_baseline(rooms, requests)
    mas_results, _ = run_mas_simulation(rooms, requests, logger=lambda *args: None)

    fifo_metrics = compute_metrics(rooms, fifo_results, "FIFO (Largest-First)")
    mas_metrics = compute_metrics(rooms, mas_results, "3-Agent MAS (Ours)")

    return fifo_metrics, mas_metrics, fifo_results, mas_results


def evaluate_all_policies(rooms=None, requests=None):
    """Evaluate FIFO, Priority-Only, Best-Fit, and 3-Agent MAS on the same dataset."""
    if rooms is None or requests is None:
        init_db()
        rooms = get_rooms()
        requests = get_requests()

    fifo_res = run_fifo_baseline(rooms, requests)
    prio_res = run_priority_only_baseline(rooms, requests)
    best_res = run_best_fit_baseline(rooms, requests)
    mas_res, _ = run_mas_simulation(rooms, requests, logger=lambda *args: None)

    metrics = [
        compute_metrics(rooms, fifo_res, "FIFO (Largest-First)"),
        compute_metrics(rooms, prio_res, "Priority-Only"),
        compute_metrics(rooms, best_res, "Best-Fit (FIFO)"),
        compute_metrics(rooms, mas_res, "3-Agent MAS (Ours)"),
    ]
    return metrics


def generate_random_requests(num_requests=14, seed=42):
    """Generate a reproducible random daily booking workload for stress-testing."""
    rng = random.Random(seed)
    slots = ["08:00-10:00", "10:00-12:00", "13:00-15:00", "15:00-17:00"]
    templates = [
        ("Exam", "Lecture Hall", "Projector,AC", (35, 78)),
        ("Exam", "Computer Lab", "PCs,Projector", (22, 48)),
        ("Lecture", "Lecture Hall", "Projector", (25, 70)),
        ("Lecture", "Any", "Projector,AC,Mic", (60, 110)),
        ("Lab", "Computer Lab", "PCs,Projector", (18, 45)),
        ("Meeting", "Any", "Whiteboard", (8, 18)),
        ("Meeting", "Any", "Projector", (10, 20)),
    ]

    reqs = []
    for i in range(1, num_requests + 1):
        prio, rtype, eq, (lo, hi) = rng.choice(templates)
        reqs.append({
            "req_id": f"RND-{i:02d}",
            "requester": f"Dept-{rng.randint(1, 5)}",
            "title": f"{prio} Session {i}",
            "priority": prio,
            "students": rng.randint(lo, hi),
            "time_slot": rng.choice(slots),
            "required_type": rtype,
            "required_equipment": eq,
            "status": "Pending",
            "assigned_room": None,
            "reason": "",
        })
    return reqs


def evaluate_random_datasets(rooms=None, num_trials=4, seed=42, num_requests=14):
    """Average metrics across multiple randomized booking workloads."""
    if rooms is None:
        init_db()
        rooms = get_rooms()

    buckets = {}
    for trial in range(num_trials):
        reqs = generate_random_requests(num_requests=num_requests, seed=seed + trial)
        for m in evaluate_all_policies(rooms, reqs):
            buckets.setdefault(m["policy"], []).append(m)

    averaged = []
    for policy, items in buckets.items():
        n = len(items)
        averaged.append({
            "policy": policy,
            "trials": n,
            "avg_allocated": round(sum(x["allocated"] for x in items) / n, 1),
            "avg_total": round(sum(x["total_requests"] for x in items) / n, 1),
            "avg_high_pct": round(
                sum((x["high_served"] / x["high_total"] * 100) if x["high_total"] else 0 for x in items) / n,
                1,
            ),
            "avg_utilization_pct": round(sum(x["avg_utilization_pct"] for x in items) / n, 1),
            "avg_energy_kwh": round(sum(x["total_energy_kwh"] for x in items) / n, 1),
            "avg_cost_lkr": round(sum(x["energy_cost_lkr"] for x in items) / n, 0),
        })
    return averaged


def make_comparison_figure(fifo_metrics, mas_metrics):
    """Side-by-side Matplotlib bar chart comparing FIFO vs. 3-Agent MAS."""
    return make_all_policies_figure([fifo_metrics, mas_metrics])


def make_all_policies_figure(all_metrics):
    """Side-by-side Matplotlib bar chart across all evaluated allocation policies."""
    labels = [m["policy"].replace(" (", "\n(") for m in all_metrics]
    util_colors = ["#94a3b8", "#f59e0b", "#38bdf8", "#15803d"][: len(all_metrics)]
    cost_colors = ["#dc2626", "#ea580c", "#0284c7", "#15803d"][: len(all_metrics)]

    fig, axes = plt.subplots(1, 2, figsize=(10.2, 4.1))
    fig.patch.set_facecolor("white")

    # Chart 1: Average Room Utilization Rate (%)
    util_vals = [m["avg_utilization_pct"] for m in all_metrics]
    bars1 = axes[0].bar(labels, util_vals, color=util_colors, width=0.58, edgecolor="#1e293b", linewidth=0.6)
    axes[0].set_title("Average Room Utilization Rate (%)", fontsize=11, fontweight="bold", pad=10, color="#14532d")
    axes[0].set_ylabel("Utilization (%)")
    axes[0].set_ylim(0, 112)
    axes[0].tick_params(axis="x", labelsize=8.3)
    axes[0].grid(axis="y", linestyle="--", alpha=0.4)
    for bar, val in zip(bars1, util_vals):
        axes[0].text(
            bar.get_x() + bar.get_width() / 2, val + 2.2, f"{val:.1f}%",
            ha="center", va="bottom", fontweight="bold", fontsize=9,
        )

    # Chart 2: Daily Energy Consumption Cost (LKR)
    cost_vals = [m["energy_cost_lkr"] for m in all_metrics]
    kwh_vals = [m["total_energy_kwh"] for m in all_metrics]
    bars2 = axes[1].bar(labels, cost_vals, color=cost_colors, width=0.58, edgecolor="#1e293b", linewidth=0.6)
    axes[1].set_title("Daily Energy Consumption Cost (LKR)", fontsize=11, fontweight="bold", pad=10, color="#14532d")
    axes[1].set_ylabel("Cost (LKR)")
    axes[1].set_ylim(0, max(cost_vals) * 1.30 if cost_vals and max(cost_vals) > 0 else 100)
    axes[1].tick_params(axis="x", labelsize=8.3)
    axes[1].grid(axis="y", linestyle="--", alpha=0.4)
    for bar, cost, kwh in zip(bars2, cost_vals, kwh_vals):
        axes[1].text(
            bar.get_x() + bar.get_width() / 2, cost + (max(cost_vals) * 0.03),
            f"Rs. {cost:,.0f}\n({kwh:.1f} kWh)",
            ha="center", va="bottom", fontweight="bold", fontsize=8,
        )

    fig.suptitle("Policy Comparison: Room Utilization vs. Daily Energy Cost", fontsize=12.5, fontweight="bold", y=1.02, color="#14532d")
    plt.tight_layout()
    return fig


if __name__ == "__main__":
    print("=== SAMPLE DATASET (8 ROOMS, 12 REQUESTS) ===")
    all_m = evaluate_all_policies()
    for m in all_m:
        print(
            f"  {m['policy']:22s} | Alloc: {m['allocated']:2d}/{m['total_requests']:2d} "
            f"| High: {m['high_served']}/{m['high_total']} | Util: {m['avg_utilization_pct']:5.1f}% "
            f"| Energy: {m['total_energy_kwh']:6.1f} kWh | Cost: Rs. {m['energy_cost_lkr']:9,.2f}"
        )

    print("\n=== RANDOMIZED MULTI-TRIAL AVERAGE (4 TRIALS x 14 REQUESTS) ===")
    rand_m = evaluate_random_datasets()
    for m in rand_m:
        print(
            f"  {m['policy']:22s} | Alloc: {m['avg_allocated']:4.1f}/{m['avg_total']:4.1f} "
            f"| High: {m['avg_high_pct']:5.1f}% | Util: {m['avg_utilization_pct']:5.1f}% "
            f"| Energy: {m['avg_energy_kwh']:5.1f} kWh | Cost: Rs. {m['avg_cost_lkr']:8,.0f}"
        )
