"""Measure stop-plan optimization with the shared evaluator's automatic router."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from allocation_snapshot import allocate, validate
from benchmarks_v2.benchmark import EPS, RoadGraph, evaluate
from optimization import MAX_PLANNED_MAKESPAN_GROWTH, optimize


def allocate_case(case):
    """Adapt the provided allocation.py snapshot to the benchmark JSON."""
    graph = RoadGraph(case)
    stations = {station["id"]: station for station in case["stations"]}
    station_nodes = {sid: station["node_id"] for sid, station in stations.items()}
    current = {sid: station["available"] for sid, station in stations.items()}
    target = {sid: station["target"] for sid, station in stations.items()}
    starts = [(truck["start_node_id"],) for truck in case["trucks"]]

    def distance_as_minutes(origin, destination):
        source_node = origin[0] if isinstance(origin, tuple) else station_nodes[origin]
        path = graph.path(source_node, station_nodes[destination])
        return path[1] if path is not None else float("inf")

    sol = allocate(current, target, starts, 10, distance_as_minutes)
    validate(sol, current, target, starts, 10)
    if sol.leftover:
        raise ValueError(f"Allocation has unresolved imbalances: {sol.leftover}")
    return {
        "routes": [
            {
                "truck_id": truck["id"],
                "stops": [
                    {
                        "station_id": stop["station"],
                        "pickup": max(0, stop["delta"]),
                        "drop": max(0, -stop["delta"]),
                    }
                    for stop in sol.plan[van]
                ],
            }
            for van, truck in enumerate(case["trucks"])
        ]
    }


def _metrics(case, solution, prefix):
    try:
        result = evaluate(case, solution)
    except ValueError as error:
        return {
            f"{prefix}_feasible": False,
            f"{prefix}_makespan_minutes": None,
            f"{prefix}_distance_km": None,
            f"{prefix}_error": str(error),
        }
    return {
        f"{prefix}_feasible": result["complete"],
        f"{prefix}_makespan_minutes": result["makespan_minutes"],
        f"{prefix}_distance_km": result["distance_km"],
        f"{prefix}_error": "" if result["complete"] else "Incomplete",
    }


def _run_case(args):
    root, entry, budget = args
    raw = (root / entry["file"]).read_bytes()
    if sha256(raw).hexdigest() != entry["sha256"]:
        raise ValueError(f"Manifest hash mismatch for {entry['id']}")
    case = json.loads(raw)
    planning_case = {**case, "events": []}
    initial = allocate_case(planning_case)
    start = perf_counter()
    optimized = optimize(planning_case, initial, max_candidates=budget)
    runtime = perf_counter() - start
    row = {
        "case_id": entry["id"],
        "difficulty": entry["difficulty"],
        "period": entry["period"],
        "closures": entry["closures"],
        "optimization_seconds": runtime,
    }
    row.update(_metrics(case, initial, "initial"))
    row.update(_metrics(case, optimized, "optimized"))
    goal = {station["id"]: station["target"] for station in case["stations"]}
    initial_forecast, optimized_forecast = [
        evaluate(planning_case, plan) for plan in (initial, optimized)
    ]
    if any(not result["complete"] or result["final_stock"] != goal
           for result in (initial_forecast, optimized_forecast)):
        raise ValueError(f"Incomplete plan on {entry['id']}")
    relative_limit = initial_forecast["makespan_minutes"] * (1 + MAX_PLANNED_MAKESPAN_GROWTH)
    planning_limit = min(case["deadline_minutes"], relative_limit)
    if optimized_forecast["makespan_minutes"] > planning_limit + EPS:
        raise ValueError(f"Planning ceiling exceeded on {entry['id']}")
    if not row["initial_feasible"] or not row["optimized_feasible"]:
        raise ValueError(f"Incomplete dynamic replay on {entry['id']}")
    row.update({
        "initial_planned_makespan_minutes": initial_forecast["makespan_minutes"],
        "optimized_planned_makespan_minutes": optimized_forecast["makespan_minutes"],
        "planning_ceiling_minutes": planning_limit,
        "replay_ceiling_exceeded": row["optimized_makespan_minutes"] >
                                   row["initial_makespan_minutes"] * (1 + MAX_PLANNED_MAKESPAN_GROWTH) + EPS,
    })
    for metric in ("makespan_minutes", "distance_km"):
        before, after = row[f"initial_{metric}"], row[f"optimized_{metric}"]
        percent = None
        if row["initial_feasible"] and row["optimized_feasible"]:
            percent = 100 * (before - after) / before if before else 0.0
        row[f"{metric}_improvement_pct"] = percent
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
