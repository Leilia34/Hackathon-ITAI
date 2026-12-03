"""Measure Hill Climbing on the integrated team solver.

Both plans are produced without future closures, then replayed by the same
team simulator and independently evaluated using explicit paths. The legacy
future_aware_* CSV fields are retained for compatibility; they test that the
allocator ignores events, not a separate clairvoyant algorithm.
"""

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
from simulation import simulate_detailed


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


def checked_metrics(case, solution):
    """Use identical dynamic replay and independent evaluation for both plans."""
    planned = stop_plan(solution)
    replay = simulate_detailed(case, planned)
    explicit = replay["solution"]
    result = evaluate(case, explicit)
    metrics = replay["metrics"]
    goal = {station["id"]: station["target"] for station in case["stations"]}
    complete = (result["complete"] and metrics["complete"]
                and result["final_stock"] == goal
                and stop_plan(explicit) == planned)
    if complete:
        for name in ("distance_km", "makespan_minutes", "unmet_target"):
            if abs(metrics[name] - result[name]) > EPS:
                raise ValueError(f"Simulator disagrees with evaluator on {name}")
    # Allocation's validator is for static station-only plans, not explicit paths.
    if not case["events"]:
        validation = validate(case, planned)
        complete = complete and validation.ok
        if complete:
            for name in ("distance_km", "makespan_minutes"):
                if abs(validation.metrics[name] - result[name]) > EPS:
                    raise ValueError(f"Static validator disagrees with evaluator on {name}")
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
    try:
        initial = allocate(planning)
        # Validate station-only output on the planning snapshot.
        validation = validate(planning, initial)
        if not validation.ok:
            raise ValueError(f"Initial allocation: {validation.errors}")
        _, initial_forecast, initial_complete = checked_metrics(planning, initial)
        row["initial_planned_makespan_minutes"] = initial_forecast
        before_km, before_time, before_complete = checked_metrics(case, initial)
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

        after_km, after_time, after_complete = checked_metrics(case, optimized)
        row.update(optimized_feasible=after_complete, optimized_distance_km=after_km,
                   optimized_makespan_minutes=after_time,
                   replay_ceiling_exceeded=after_time > before_time * (1 + MAX_PLANNED_MAKESPAN_GROWTH) + EPS)
        if before_complete and after_complete:
            for name, before, after in (("distance_km", before_km, after_km),
                                        ("makespan_minutes", before_time, after_time)):
                row[f"{name}_improvement_pct"] = 100 * (before - after) / before if before else None
        else:
            row["error"] = "One or both dynamic replays incomplete"
    except (ValueError, KeyError, TypeError) as error:
        row["error"] = str(error)

    try:
        initial = allocate(planning)
        aware = allocate(case)
        row["future_events_changed_allocation"] = stop_plan(aware) != stop_plan(initial)
        if row["future_events_changed_allocation"]:
            raise ValueError("Allocation changed when future events were supplied")
        if not validate(planning, aware).ok:
            raise ValueError("Allocation with future events produced an incomplete or invalid plan")
        km, minutes, complete = checked_metrics(case, aware)
        row.update(future_aware_distance_km=km, future_aware_makespan_minutes=minutes,
                   future_aware_feasible=complete)
    except (ValueError, KeyError, TypeError) as error:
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

    args.output.parent.mkdir(parents=True, exist_ok=True)
    all_rows = []
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        with args.output.open("w", newline="", encoding="utf-8") as file:
            rows = executor.map(_run_case, cases, chunksize=4)
            first = next(rows)
            writer = csv.DictWriter(file, fieldnames=first.keys())
            writer.writeheader()
            writer.writerow(first)
            all_rows.append(first)
            for index, row in enumerate(rows, start=2):
                writer.writerow(row)
                all_rows.append(row)
                if index % 100 == 0:
                    file.flush()
                    print(f"Evaluated {index}", flush=True)

    paired = [r for r in all_rows if r["initial_feasible"] and r["optimized_feasible"] and not r["error"]]
    failures = [r["case_id"] for r in all_rows if r["error"] or r["future_aware_error"]
                or not r["initial_feasible"] or not r["optimized_feasible"] or not r["future_aware_feasible"]]
    summary = {
        "cases": len(all_rows), "paired_complete_cases": len(paired),
        "initial_complete": sum(r["initial_feasible"] for r in all_rows),
        "optimized_complete": sum(r["optimized_feasible"] for r in all_rows),
        "future_events_changed_allocation": sum(r["future_events_changed_allocation"] is True for r in all_rows),
        "dynamic_makespan_growth_over_5_percent": sum(r["replay_ceiling_exceeded"] is True for r in paired),
        "max_candidates": args.max_candidates, "failed_cases": failures,
    }
    for metric in ("distance_km", "makespan_minutes"):
        before = sum(r[f"initial_{metric}"] for r in paired)
        after = sum(r[f"optimized_{metric}"] for r in paired)
        summary[metric] = {
            "initial_mean": before / len(paired) if paired else None,
            "optimized_mean": after / len(paired) if paired else None,
            "aggregate_reduction_percent": 100 * (before - after) / before if before else None,
        }
    path = args.output.with_suffix(".summary.json")
    path.write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"CSV: {args.output}\nSummary: {path}")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
