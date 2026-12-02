"""Compare team allocation and optimization with the same team path replay."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from allocation import allocate, validate
from benchmarks_v2.benchmark import EPS, evaluate
from optimization import MAX_PLANNED_MAKESPAN_GROWTH, optimize
from pathfinding import find_path


def stop_plan(solution):
    """Keep the stops and quantities, leaving both plans' paths to the replay."""
    return {"routes": [
        {"truck_id": route["truck_id"], "stops": [
            {
                "station_id": stop["station_id"],
                "pickup": stop.get("pickup", 0),
                "drop": stop.get("drop", 0),
            }
            for stop in route["stops"]
        ]}
        for route in sorted(solution["routes"], key=lambda route: route["truck_id"])
        if route["stops"]
    ]}


def attach_replay_paths(case, solution):
    """Resolve each leg using only closures announced at the current node."""
    events = sorted(case["events"], key=lambda event: event["at_minute"])
    edges = {edge["id"]: edge for edge in case["edges"]}
    stations = {station["id"]: station["node_id"] for station in case["stations"]}
    starts = {truck["id"]: truck["start_node_id"] for truck in case["trucks"]}
    result = stop_plan(solution)

    for route in result["routes"]:
        node, minute, event_index = starts[route["truck_id"]], 0.0, 0
        closed = set()
        for stop in route["stops"]:
            target = stations[stop["station_id"]]
            path = []
            while node != target:
                while event_index < len(events) and events[event_index]["at_minute"] <= minute + EPS:
                    closed.update(events[event_index]["edge_ids"])
                    event_index += 1
                leg = find_path(case, node, target, closed_edges=closed, cost_mode="time")
                if leg is None:
                    raise ValueError(f"{route['truck_id']}: unreachable station {stop['station_id']}")
                edge_id = leg.edge_ids[0]
                edge = edges[edge_id]
                path.append(edge_id)
                minute += edge["travel_minutes"][case["period"]]
                if minute > case["deadline_minutes"] + EPS:
                    raise ValueError(f"{route['truck_id']}: deadline exceeded")
                node = edge["to"]
            stop["edge_ids"] = path
    return result


def checked_metrics(case, solution, *, check_reference=False):
    explicit = attach_replay_paths(case, solution)
    result = evaluate(case, explicit)
    validation = validate(case, explicit)
    goal = {station["id"]: station["target"] for station in case["stations"]}
    complete = result["complete"] and validation.ok and result["final_stock"] == goal
    for name in ("distance_km", "makespan_minutes"):
        if validation.ok and abs(validation.metrics[name] - result[name]) > EPS:
            raise ValueError(f"Team validator disagrees with evaluator on {name}")
    if check_reference:
        reference = evaluate(case, stop_plan(solution))
        if (reference["final_stock"] != result["final_stock"]
                or reference["complete"] != result["complete"]
                or any(abs(reference[key] - result[key]) > EPS
                       for key in ("distance_km", "makespan_minutes"))
                or any(a["edge_ids"] != b["edge_ids"]
                       for a, b in zip(reference["routes"], result["routes"]))):
            raise ValueError("Shared automatic replay differs from team pathfinding replay")
    return result["distance_km"], result["makespan_minutes"], complete


def _run_case(args):
    root, entry, budget = args
    raw = (root / entry["file"]).read_bytes()
    if sha256(raw).hexdigest() != entry["sha256"]:
        raise ValueError(f"Manifest hash mismatch for {entry['id']}")
    case = json.loads(raw)
    planning = {**case, "events": []}
    row = {
        "case_id": entry["id"], "difficulty": entry["difficulty"],
        "period": entry["period"], "closures": entry["closures"],
        "optimization_seconds": None,
        "initial_feasible": False, "initial_distance_km": None, "initial_makespan_minutes": None,
        "optimized_feasible": False, "optimized_distance_km": None, "optimized_makespan_minutes": None,
        "initial_planned_makespan_minutes": None, "optimized_planned_makespan_minutes": None,
        "planning_ceiling_minutes": None, "replay_ceiling_exceeded": None,
        "distance_km_improvement_pct": None, "makespan_minutes_improvement_pct": None,
        "future_events_changed_allocation": None, "future_aware_feasible": False,
        "future_aware_distance_km": None, "future_aware_makespan_minutes": None,
        "error": "", "future_aware_error": "",
    }
    initial = allocate(planning)
    try:
        # The allocator's explicit output is checked on the same planning case.
        validation = validate(planning, initial)
        if not validation.ok:
            raise ValueError(f"Initial allocation: {validation.errors}")
        _, initial_forecast, initial_complete = checked_metrics(planning, initial)
        row["initial_planned_makespan_minutes"] = initial_forecast
        before_km, before_time, before_complete = checked_metrics(case, initial, check_reference=True)
        row.update(initial_feasible=before_complete, initial_distance_km=before_km,
                   initial_makespan_minutes=before_time)

        start = perf_counter()
        optimized = optimize(planning, initial, max_candidates=budget)
        row["optimization_seconds"] = perf_counter() - start
        _, after_plan, after_plan_complete = checked_metrics(planning, optimized)
        limit = min(case["deadline_minutes"], initial_forecast * (1 + MAX_PLANNED_MAKESPAN_GROWTH))
        row.update(optimized_planned_makespan_minutes=after_plan, planning_ceiling_minutes=limit)
        if not initial_complete or not after_plan_complete or after_plan > limit + EPS:
            raise ValueError("Incomplete planning solution or makespan limit exceeded")

        after_km, after_time, after_complete = checked_metrics(case, optimized, check_reference=True)
        row.update(optimized_feasible=after_complete, optimized_distance_km=after_km,
                   optimized_makespan_minutes=after_time,
                   replay_ceiling_exceeded=after_time > before_time * (1 + MAX_PLANNED_MAKESPAN_GROWTH) + EPS)
        if before_complete and after_complete:
            for name, before, after in (("distance_km", before_km, after_km),
                                        ("makespan_minutes", before_time, after_time)):
                row[f"{name}_improvement_pct"] = 100 * (before - after) / before if before else None
        else:
            row["error"] = "One or both dynamic replays incomplete"
    except ValueError as error:
        row["error"] = str(error)

    try:
        aware = allocate(case)
        row["future_events_changed_allocation"] = stop_plan(aware) != stop_plan(initial)
        if not validate(case, aware).ok:
            raise ValueError("Allocation with future events produced an incomplete or invalid plan")
        km, minutes, complete = checked_metrics(case, aware, check_reference=True)
        row.update(future_aware_distance_km=km, future_aware_makespan_minutes=minutes,
                   future_aware_feasible=complete)
    except ValueError as error:
        row["future_aware_error"] = str(error)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "benchmarks_v2/manifest.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-candidates", type=int, default=5_000)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    entries = json.loads(args.manifest.read_text(encoding="utf-8"))["cases"][:args.limit]
    cases = [(args.manifest.parent, entry, args.max_candidates) for entry in entries]
    if not cases:
        parser.error("No cases selected")

    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        with args.output.open("w", newline="", encoding="utf-8") as file:
            rows = executor.map(_run_case, cases, chunksize=4)
            first = next(rows)
            writer = csv.DictWriter(file, fieldnames=first.keys())
            writer.writeheader()
            writer.writerow(first)
            for index, row in enumerate(rows, start=2):
                writer.writerow(row)
                if index % 100 == 0:
                    file.flush()
                    print(f"Evaluated {index}", flush=True)


if __name__ == "__main__":
    main()
