"""Run the scooter rebalancing pipeline for a single benchmark case."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

from benchmarks_v2.benchmark import evaluate, greedy, validate_case, parse_routes


def read_json(path):
    with Path(path).open(encoding="utf-8") as file:
        return json.load(file)


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=2, ensure_ascii=False, allow_nan=False)
        file.write("\n")


def check_solution(case, solution, *, explicit_paths=False):
    trucks = {truck["id"]: truck for truck in case["trucks"]}
    stations = {station["id"]: station for station in case["stations"]}
    plans = parse_routes(solution, trucks, stations)
    if explicit_paths:
        for truck_id, stops in plans.items():
            for i, stop in enumerate(stops):
                if "edge_ids" not in stop:
                    raise ValueError(f"{truck_id}: stop {i} is missing edge_ids")


def solve(case, *, allocator=None, optimizer=None, simulator=None):
    """Return (solution, reroute log, evaluation) using the team modules.

    Optional function arguments allow isolated integration tests.
    Initial planning must not see future road-closure events.
    """
    validate_case(case)
    if allocator is None:
        from allocation import allocate
        allocator = allocate
    if optimizer is None:
        from optimization import optimize
        optimizer = optimize
    if simulator is None:
        from simulation import simulate
        simulator = simulate

    planning_case = deepcopy(case)
    planning_case["events"] = []
    initial = allocator(deepcopy(planning_case))
    check_solution(case, initial)
    optimized = optimizer(deepcopy(planning_case), deepcopy(initial))
    check_solution(case, optimized)
    solution, reroute_log = simulator(deepcopy(case), deepcopy(optimized))
    check_solution(case, solution, explicit_paths=True)
    if not isinstance(reroute_log, dict) or set(reroute_log) != {"reroutes"} or not isinstance(reroute_log["reroutes"], list):
        raise ValueError("Expected reroute log in the form {'reroutes': [...]}")
    evaluation = evaluate(case, solution)
    return solution, reroute_log, evaluation


def solve_reference(case):
    """Control mode only: shared greedy and the evaluator's automatic router."""
    solution = greedy(case)
    evaluation = evaluate(case, solution)
    reroutes = [dict(event, truck_id=route["truck_id"])
                for route in evaluation["routes"] for event in route["reroutes"]]
    return solution, {"reroutes": reroutes}, evaluation


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path, help="Benchmark case JSON")
    parser.add_argument("--reference", action="store_true", help="Use shared greedy for a control run, not the team solver")
    parser.add_argument("--output-dir", type=Path, default=Path("outputs"))
    args = parser.parse_args(argv)

    try:
        case = read_json(args.case)
        runner = solve_reference if args.reference else solve
        solution, reroutes, evaluation = runner(case)
        mode = "reference" if args.reference else "team"
        output = args.output_dir / mode / args.case.stem
        write_json(output / "solution.json", solution)
        write_json(output / "reroutes.json", reroutes)
        write_json(output / "evaluation.json", evaluation)
        print(f"Mode: {mode}")
        print(f"Complete: {evaluation['complete']}")
        print(f"Distance: {evaluation['distance_km']:.2f} km")
        print(f"Makespan: {evaluation['makespan_minutes']:.2f} min")
        print(f"Unmet target: {evaluation['unmet_target']}")
        print(f"Reroutes: {len(reroutes['reroutes'])}")
        print(f"Output: {output}")
        return 0 if evaluation["complete"] else 1
    except (OSError, ValueError, TypeError, KeyError, ImportError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
