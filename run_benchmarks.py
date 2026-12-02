"""Run benchmark cases, record failures and compare complete explicit routes."""

import argparse
import csv
from collections import Counter
from pathlib import Path
from statistics import mean
from time import perf_counter

from main import check_solution, read_json, solve, solve_reference, write_json
from benchmarks_v2.benchmark import evaluate

ROOT = Path(__file__).resolve().parent
METRICS = ("unmet_target", "target_coverage", "distance_km", "makespan_minutes",
           "vehicle_minutes", "reroute_count")
FIELDS = ("case_id", "difficulty", "period", "method", "path_mode", "status",
          "complete", *METRICS, "logged_reroutes", "runtime_ms", "error")


def reference_explicit(case):
    """Freeze the reference router's reactive replay, then validate explicit legs.

    This is the official greedy + official router, not a team algorithm.
    Only complete reference replays can be converted without dropping stops.
    """
    _, log, replay = solve_reference(case)
    if not replay["complete"]:
        raise ValueError("Reference replay incomplete; cannot export complete explicit paths")
    routes = []
    for route in replay["routes"]:
        stops, offset = [], 0
        for visit in route["visits"]:
            end = visit["edges_traversed"]
            stops.append({"station_id": visit["station_id"],
                          "pickup": visit["pickup"], "drop": visit["drop"],
                          "edge_ids": route["edge_ids"][offset:end]})
            offset = end
        routes.append({"truck_id": route["truck_id"], "stops": stops})
    solution = {"routes": routes}
    check_solution(case, solution, explicit_paths=True)
    result = evaluate(case, solution)
    for key in ("complete", "unmet_target", "distance_km", "makespan_minutes"):
        if result[key] != replay[key]:
            raise ValueError(f"Reference explicit replay mismatch: {key}")
    return solution, log, result


def run_case(case, method, runner, save_dir=None):
    row = {"case_id": case["id"], "difficulty": case["difficulty"],
           "period": case["period"], "method": method,
           "path_mode": "automatic" if method == "reference_auto" else "explicit"}
    started = perf_counter()
    try:
        solution, log, result = runner(case)
        row["runtime_ms"] = (perf_counter() - started) * 1000
        row.update({key: result[key] for key in METRICS})
        row.update(complete=result["complete"],
                   status="ok" if result["complete"] else "incomplete",
                   logged_reroutes=len(log["reroutes"]))
        if save_dir is not None:
            directory = save_dir / method / case["id"]
            write_json(directory / "solution.json", solution)
            write_json(directory / "reroutes.json", log)
            write_json(directory / "evaluation.json", result)
    except Exception as exc:
        # Batch testing must continue when one case fails.
        row["runtime_ms"] = row.get("runtime_ms", (perf_counter() - started) * 1000)
        row.update(status="error", complete=False,
                   error=f"{type(exc).__name__}: {exc}")
    return row


def summarize(rows):
    result = {"methods": {}, "paired_explicit_comparison": {}}
    groups = sorted({row["difficulty"] for row in rows}) + ["all"]
    for group in groups:
        subset = [r for r in rows if group == "all" or r["difficulty"] == group]
        for method in sorted({r["method"] for r in subset}):
            selected = [r for r in subset if r["method"] == method]
            complete = [r for r in selected if r["status"] == "ok"]
            counts = Counter(r["status"] for r in selected)
            result["methods"].setdefault(method, {})[group] = {
                "cases": len(selected), "complete": len(complete),
                "incomplete": counts["incomplete"], "errors": counts["error"],
                "completion_rate": len(complete) / len(selected),
                "mean_distance_km_complete": mean(r["distance_km"] for r in complete) if complete else None,
                "mean_makespan_minutes_complete": mean(r["makespan_minutes"] for r in complete) if complete else None,
                "mean_runtime_ms_complete": mean(r["runtime_ms"] for r in complete) if complete else None,
            }
        team = {r["case_id"]: r for r in subset if r["method"] == "team" and r["status"] == "ok"}
        ref = {r["case_id"]: r for r in subset if r["method"] == "reference_explicit" and r["status"] == "ok"}
        common = sorted(team.keys() & ref.keys())
        if common:
            comparison = {"paired_complete_cases": len(common)}
            for key in ("distance_km", "makespan_minutes"):
                team_total = sum(team[c][key] for c in common)
                ref_total = sum(ref[c][key] for c in common)
                comparison[key] = {"team_total": team_total, "reference_total": ref_total,
                                   "reduction_percent": 100 * (ref_total-team_total)/ref_total if ref_total else None}
            result["paired_explicit_comparison"][group] = comparison
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=ROOT / "benchmarks_v2/cases")
    parser.add_argument("--pattern", default="*.json", help="Case filename glob")
    parser.add_argument("--limit", type=int, help="Run only the first N sorted cases")
    parser.add_argument("--mode", choices=("reference", "team", "compare"), default="compare")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "results")
    parser.add_argument("--save-solutions", action="store_true")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    paths = sorted(args.cases.glob(args.pattern))[:args.limit]
    if not paths:
        parser.error("No matching benchmark cases")
    methods = {"reference": [("reference_auto", solve_reference)],
               "team": [("team", solve)],
               "compare": [("team", solve), ("reference_explicit", reference_explicit)]}[args.mode]
    # Detect missing team modules before starting a potentially long batch.
    if args.mode != "reference":
        try:
            from allocation import allocate
            from optimization import optimize
            from simulation import simulate
        except ImportError as exc:
            parser.error(f"Team modules not ready: {exc}. Use --mode reference for a control run.")
    folder = args.output_dir / args.mode
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    with (folder / "metrics.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        for i, path in enumerate(paths, 1):
            try:
                case = read_json(path)
                # Corpus metadata is required for grouped summaries.
                for field in ("id", "difficulty", "period"):
                    case[field]
            except Exception as exc:
                for method, _ in methods:
                    row = {"case_id": path.stem, "difficulty": "unknown", "period": "unknown",
                           "method": method, "path_mode": "automatic" if method == "reference_auto" else "explicit",
                           "status": "error", "complete": False, "error": f"{type(exc).__name__}: {exc}"}
                    rows.append(row)
                    writer.writerow(row)
            else:
                for method, runner in methods:
                    row = run_case(case, method, runner, folder / "solutions" if args.save_solutions else None)
                    rows.append(row)
                    writer.writerow(row)
            stream.flush()
            if i == 1 or i % 25 == 0 or i == len(paths):
                print(f"{i}/{len(paths)} cases processed", flush=True)
    summary = summarize(rows)
    write_json(folder / "summary.json", summary)
    for method, groups in summary["methods"].items():
        data = groups["all"]
        print(f"{method}: {data['complete']}/{data['cases']} complete; "
              f"{data['incomplete']} incomplete; {data['errors']} errors")
    print(f"Results: {folder}")
    return int(any(row["status"] != "ok" for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
