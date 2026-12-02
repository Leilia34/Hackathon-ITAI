"""
Own tests for allocation.py (not the shared benchmark suite).

Run:
    python -m unittest test_allocation -v

The official evaluator cross-check is skipped unless benchmarks_v2/ is
available next to this file.
"""
import copy
import json
import sys
import unittest
from pathlib import Path

from allocation import allocate, validate

ROOT = Path(__file__).resolve().parent
BENCH = ROOT / "benchmarks_v2"


def tiny_case(deadline=180, events=None, extra_station=False):
    """A 3-node line A-B-C with 12 units of surplus and deficit."""
    period_times = {
        "morning": 2.0,
        "daytime": 2.0,
        "evening": 2.0,
        "night": 2.0,
    }

    def edge(edge_id, source, target, distance=1.0):
        return {
            "id": edge_id,
            "from": source,
            "to": target,
            "distance_km": distance,
            "travel_minutes": dict(period_times),
        }

    case = {
        "version": 2,
        "id": "tiny",
        "period": "morning",
        "day_type": "weekday",
        "deadline_minutes": deadline,
        "distance_model": "weighted_graph",
        "nodes": [{"id": "A"}, {"id": "B"}, {"id": "C"}]
        + ([{"id": "Z"}] if extra_station else []),
        "edges": [
            edge("A_B", "A", "B"),
            edge("B_A", "B", "A"),
            edge("B_C", "B", "C"),
            edge("C_B", "C", "B"),
        ],
        "stations": [
            {"id": "a", "node_id": "A", "available": 100, "target": 88},
            {"id": "c", "node_id": "C", "available": 50, "target": 62},
        ],
        "trucks": [
            {
                "id": "v0",
                "start_node_id": "A",
                "capacity": 10,
                "initial_load": 0,
            },
            {
                "id": "v1",
                "start_node_id": "B",
                "capacity": 10,
                "initial_load": 0,
            },
        ],
        # Events are present in the case format, but allocation ignores them.
        "events": events or [],
    }

    if extra_station:
        case["stations"].append(
            {"id": "z", "node_id": "Z", "available": 0, "target": 0}
        )

    return case


class OwnTests(unittest.TestCase):
    def test_complete_and_valid_on_simple_case(self):
        case = tiny_case()
        solution = allocate(case)
        result = validate(case, solution)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.metrics["unmet_target"], 0)

    def test_capacity_never_exceeded(self):
        case = tiny_case()
        solution = allocate(case)

        for route in solution["routes"]:
            load = 0
            truck_capacity = 10
            for stop in route["stops"]:
                load += stop.get("pickup", 0) - stop.get("drop", 0)
                self.assertGreaterEqual(load, 0)
                self.assertLessEqual(load, truck_capacity)

    def test_only_surplus_is_picked_up(self):
        solution = allocate(tiny_case())
        picked = sum(
            stop.get("pickup", 0)
            for route in solution["routes"]
            for stop in route["stops"]
        )
        self.assertEqual(picked, 12)

    def test_output_format_contains_station_stops_only(self):
        solution = allocate(tiny_case())
        self.assertEqual(set(solution), {"routes"})

        for route in solution["routes"]:
            self.assertEqual(set(route), {"truck_id", "stops"})
            for stop in route["stops"]:
                self.assertTrue(set(stop) <= {"station_id", "pickup", "drop"})
                self.assertIn("station_id", stop)
                self.assertNotIn("edge_ids", stop)

    def test_deterministic(self):
        case = tiny_case()
        self.assertEqual(
            json.dumps(allocate(case)),
            json.dumps(allocate(copy.deepcopy(case))),
        )

    def test_deadline_respected_or_reported_incomplete(self):
        case = tiny_case(deadline=3)
        solution = allocate(case)
        result = validate(case, solution)

        self.assertTrue(result.feasible)
        self.assertFalse(result.complete)
        self.assertFalse(result.ok)

    def test_no_path_is_incomplete_not_crash(self):
        case = tiny_case()
        case["edges"] = [
            edge for edge in case["edges"]
            if edge["id"] not in ("B_C", "C_B")
        ]
        solution = allocate(case)
        result = validate(case, solution)
        self.assertFalse(result.ok)

    def test_validate_rejects_incomplete_plan(self):
        self.assertFalse(validate(tiny_case(), {"routes": []}).ok)

    def test_validate_rejects_capacity_violation(self):
        case = tiny_case()
        bad_solution = {
            "routes": [
                {
                    "truck_id": "v0",
                    "stops": [{"station_id": "a", "pickup": 11}],
                }
            ]
        }
        self.assertFalse(validate(case, bad_solution).feasible)

    def test_validate_rejects_edge_ids_in_allocation_output(self):
        case = tiny_case()
        bad_solution = {
            "routes": [
                {
                    "truck_id": "v0",
                    "stops": [
                        {"station_id": "a", "pickup": 1, "edge_ids": ["A_B"]}
                    ],
                }
            ]
        }
        self.assertFalse(validate(case, bad_solution).feasible)

    def test_allocation_does_not_use_future_closure_events(self):
        case_without_events = tiny_case()
        case_with_events = tiny_case(
            events=[{"at_minute": 1, "edge_ids": ["B_C", "C_B"]}]
        )
        self.assertEqual(
            allocate(case_without_events),
            allocate(case_with_events),
        )


@unittest.skipUnless(BENCH.exists(), "benchmarks_v2/ not found")
class CrossCheckWithEvaluator(unittest.TestCase):
    """Compare validation metrics with the official benchmark evaluator."""

    def test_agreement_with_official_evaluator(self):
        sys.path.insert(0, str(BENCH))
        import benchmark

        paths = sorted((BENCH / "cases").glob("*.json"))
        sample = paths[::25] + [
            path for path in paths if path.name.startswith("edge_")
        ]

        checked = 0
        for path in sample:
            case = benchmark.read_json(path)
            case["events"] = []  # Compare static planning only
            solution = allocate(case)
            ours = validate(case, solution)
            # The evaluator/simulation layer is responsible for generating paths.
            # This check is retained for cases where the benchmark accepts
            # station-only stops and computes their paths itself.
            official = benchmark.evaluate(case, solution)
            self.assertEqual(ours.complete, official["complete"], path.name)
            self.assertAlmostEqual(
                ours.metrics["distance_km"],
                official["distance_km"],
                6,
                path.name,
            )
            self.assertAlmostEqual(
                ours.metrics["makespan_minutes"],
                official["makespan_minutes"],
                6,
                path.name,
            )
            checked += 1

        self.assertGreater(checked, 10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
