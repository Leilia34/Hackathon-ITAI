
import copy
import json
import sys
import unittest
from pathlib import Path

import allocation
from allocation import allocate, validate

ROOT = Path(__file__).resolve().parent
BENCH = ROOT / "benchmarks_v2"


def tiny_case(deadline=180, events=None, extra_station=False):
    """A 3-node line A - B - C. a: surplus 12, c: deficit 12 (own synthetic case)."""
    period_times = {"morning": 2.0, "daytime": 2.0, "evening": 2.0, "night": 2.0}

    def edge(i, f, t, km=1.0):
        return {"id": i, "from": f, "to": t, "distance_km": km, "travel_minutes": dict(period_times)}

    case = {
        "version": 2, "id": "tiny", "period": "morning", "day_type": "weekday",
        "deadline_minutes": deadline, "distance_model": "weighted_graph",
        "nodes": [{"id": "A"}, {"id": "B"}, {"id": "C"}] + ([{"id": "Z"}] if extra_station else []),
        "edges": [edge("A_B", "A", "B"), edge("B_A", "B", "A"),
                  edge("B_C", "B", "C"), edge("C_B", "C", "B")],
        "stations": [
            {"id": "a", "node_id": "A", "available": 100, "target": 88},
            {"id": "c", "node_id": "C", "available": 50, "target": 62},
        ],
        "trucks": [{"id": "v0", "start_node_id": "A", "capacity": 10, "initial_load": 0},
                   {"id": "v1", "start_node_id": "B", "capacity": 10, "initial_load": 0}],
        "events": events or [],
    }
    if extra_station:  # station on a node that nothing connects to
        case["stations"] += [{"id": "z", "node_id": "Z", "available": 0, "target": 0}]
    return case


class OwnTests(unittest.TestCase):
    def test_complete_and_valid_on_simple_case(self):
        case = tiny_case()
        sol = allocate(case)
        result = validate(case, sol)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.metrics["unmet_target"], 0)

    def test_capacity_never_exceeded(self):
        case = tiny_case()
        sol = allocate(case)
        for route in sol["routes"]:
            load = 0
            for stop in route["stops"]:
                load += stop.get("pickup", 0) - stop.get("drop", 0)
                self.assertTrue(0 <= load <= 10)

    def test_only_surplus_is_picked_up(self):
        case = tiny_case()
        sol = allocate(case)
        picked = sum(s.get("pickup", 0) for r in sol["routes"] for s in r["stops"])
        self.assertEqual(picked, 12)  # exactly the surplus, station a keeps its target

    def test_output_format(self):
        sol = allocate(tiny_case())
        self.assertEqual(set(sol), {"routes"})
        for route in sol["routes"]:
            self.assertEqual(set(route), {"truck_id", "stops"})
            for stop in route["stops"]:
                self.assertTrue(set(stop) <= {"station_id", "pickup", "drop", "edge_ids"})
                self.assertIn("edge_ids", stop)

    def test_deterministic(self):
        case = tiny_case()
        self.assertEqual(json.dumps(allocate(case)), json.dumps(allocate(copy.deepcopy(case))))

    def test_deadline_respected_or_reported_incomplete(self):
        case = tiny_case(deadline=3)  # too short to finish
        sol = allocate(case)
        result = validate(case, sol)
        self.assertTrue(result.feasible)       # never breaks the deadline
        self.assertFalse(result.complete)      # but is reported as incomplete
        self.assertFalse(result.ok)

    def test_no_path_is_incomplete_not_crash(self):
        case = tiny_case()
        case["edges"] = [e for e in case["edges"] if e["id"] not in ("B_C", "C_B")]
        sol = allocate(case)
        result = validate(case, sol)
        self.assertFalse(result.ok)

    def test_validate_rejects_incomplete_plan(self):
        case = tiny_case()
        self.assertFalse(validate(case, {"routes": []}).ok)

    def test_validate_rejects_capacity_violation(self):
        case = tiny_case()
        bad = {"routes": [{"truck_id": "v0", "stops": [
            {"station_id": "a", "pickup": 11, "edge_ids": []}]}]}
        self.assertFalse(validate(case, bad).feasible)

    def test_closed_road_is_avoided_when_a_detour_exists(self):
        case = tiny_case(events=[{"at_minute": 1, "edge_ids": ["B_C", "C_B"]}])
        # add a detour A - C
        case["edges"] += [
            {"id": "A_C", "from": "A", "to": "C", "distance_km": 3.0,
             "travel_minutes": {"morning": 6, "daytime": 6, "evening": 6, "night": 6}},
            {"id": "C_A", "from": "C", "to": "A", "distance_km": 3.0,
             "travel_minutes": {"morning": 6, "daytime": 6, "evening": 6, "night": 6}}]
        sol = allocate(case)
        self.assertTrue(validate(case, sol).ok)


@unittest.skipUnless(BENCH.exists(), "benchmarks_v2/ not found")
class CrossCheckWithEvaluator(unittest.TestCase):
    """Compares our validate() with the official evaluator on a sample of cases."""

    def test_agreement_with_official_evaluator(self):
        sys.path.insert(0, str(BENCH))
        import benchmark
        paths = sorted((BENCH / "cases").glob("*.json"))
        sample = paths[::25] + [p for p in paths if p.name.startswith("edge_")]
        checked = 0
        for path in sample:
            case = benchmark.read_json(path)
            sol = allocate(case)
            ours = validate(case, sol)
            official = benchmark.evaluate(case, sol)  # raises if infeasible
            self.assertEqual(ours.complete, official["complete"], path.name)
            self.assertAlmostEqual(ours.metrics["distance_km"], official["distance_km"], 6, path.name)
            self.assertAlmostEqual(ours.metrics["makespan_minutes"], official["makespan_minutes"], 6, path.name)
            checked += 1
        self.assertGreater(checked, 10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
