"""Tests for the team JSON allocation and pathfinding contracts."""

from collections import Counter
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from allocation import allocate, validate
from benchmarks_v2.benchmark import EPS, evaluate, read_json
from optimization import RouteMetrics, optimize
from pathfinding import PathResult, find_path


CASES = Path(__file__).resolve().parent / "benchmarks_v2/cases"


def case_named(name):
    return read_json(CASES / f"{name}.json")


def transfer_plan(truck="v0", count=6):
    return {"routes": [{"truck_id": truck, "stops": [
        {"station_id": "a", "pickup": count},
        {"station_id": "d", "drop": count},
    ]}]}


class OptimizationTests(unittest.TestCase):
    def assert_valid(self, case, plan):
        validation = validate(case, plan)
        self.assertTrue(validation.ok, validation.errors)
        result = evaluate(case, plan)
        self.assertTrue(result["complete"])
        self.assertEqual(result["final_stock"], validation.metrics["final_stock"])
        return result

    def test_empty_plan_is_kept(self):
        case = case_named("edge_balanced")
        initial = allocate(case)
        self.assertIs(optimize(case, initial), initial)
        self.assertEqual(self.assert_valid(case, initial)["distance_km"], 0)

    def test_single_trip_at_exact_capacity(self):
        case = case_named("edge_single_transfer")
        case["stations"][0]["available"] = 10
        case["stations"][2]["available"] = 140
        initial = allocate(case)
        self.assertEqual(initial["routes"][0]["stops"][0]["pickup"], 10)
        result = optimize(case, initial)
        self.assertIs(result, initial)
        self.assertEqual(self.assert_valid(case, result)["distance_km"], 2)

    def test_invalid_load_or_station_stock(self):
        case = case_named("edge_single_transfer")
        drops_first = transfer_plan()
        drops_first["routes"][0]["stops"].reverse()
        for plan in (drops_first, transfer_plan(count=11), transfer_plan(count=7)):
            with self.subTest(plan=plan):
                self.assertFalse(validate(case, plan).ok)
                with self.assertRaisesRegex(ValueError, "initial allocation is infeasible"):
                    optimize(case, plan)

    def test_drop_must_precede_pickup_at_a_combined_stop(self):
        case = case_named("edge_single_transfer")
        plan = transfer_plan()
        plan["routes"][0]["stops"][0].update(pickup=7, drop=1)
        self.assertFalse(validate(case, plan).ok)
        with self.assertRaisesRegex(ValueError, "initial allocation is infeasible"):
            optimize(case, plan)

    def test_unreachable_candidate_is_rejected_without_losing_baseline(self):
        case = case_named("edge_single_transfer")
        case["edges"] = [edge for edge in case["edges"] if "B" not in (edge["from"], edge["to"])]
        initial = allocate(case)
        with patch("pathfinding.find_path", wraps=find_path) as wrapped:
            self.assertIs(optimize(case, initial), initial)
        self.assertTrue(any(call.args[1:3] == ("B", "A") for call in wrapped.call_args_list))
        self.assertIsNone(find_path(case, "B", "A"))
        self.assert_valid(case, initial)

    def test_initial_unreachable_plan_is_reported(self):
        case = case_named("edge_single_transfer")
        case["edges"] = [edge for edge in case["edges"] if "B" not in (edge["from"], edge["to"])]
        with self.assertRaisesRegex(ValueError, "initial allocation is infeasible"):
            optimize(case, transfer_plan(truck="v1"))

    def test_named_and_legacy_path_callbacks_keep_minutes_and_kilometers_distinct(self):
        case = case_named("edge_single_transfer")
        initial = transfer_plan()
        for leg in (PathResult(("A_X", "X_D"), 2, 4), (("A_X", "X_D"), 4, 2)):
            with self.subTest(leg=leg):
                def inspect_cost(routes, starts, current, target, cap, cost, *args, **kwargs):
                    self.assertEqual(cost((None, "A"), ("d", "D"), 0), (4, 2))
                    self.assertIsNone(cost((None, "B"), ("d", "D"), 0))
                    return None

                def callback(start, end):
                    return leg if (start, end) == ("A", "D") else None

                with patch("optimization._search", side_effect=inspect_cost):
                    self.assertIs(optimize(case, initial, path=callback), initial)

    def test_route_can_move_to_the_better_positioned_truck(self):
        case = case_named("edge_single_transfer")
        initial = transfer_plan(truck="v1")
        before = self.assert_valid(case, initial)
        recorded = deepcopy(initial)
        result = optimize(case, initial)
        after = self.assert_valid(case, result)
        self.assertEqual(initial, recorded)
        self.assertEqual(after["distance_km"], 2)
        self.assertLess(after["distance_km"], before["distance_km"])

    def test_default_search_improves_distance_under_fixed_makespan_cap(self):
        case = case_named("medium_morning_s11")
        planning = {**case, "events": []}
        initial = allocate(planning)
        baseline = self.assert_valid(planning, initial)
        result = optimize(case, initial)
        optimized = self.assert_valid(planning, result)
        self.assertLess(optimized["distance_km"], baseline["distance_km"])
        self.assertLessEqual(optimized["makespan_minutes"], baseline["makespan_minutes"] * 1.05 + EPS)

    def test_deadline_is_enforced(self):
        case = case_named("edge_single_transfer")
        initial = allocate(case)
        case["deadline_minutes"] = 0.1
        with self.assertRaisesRegex(ValueError, "initial allocation is infeasible"):
            optimize(case, initial)

    def test_future_closures_are_hidden_and_input_is_preserved(self):
        case = case_named("edge_closure_detour")
        planning = {**case, "events": []}
        initial = allocate(planning)
        snapshots = deepcopy((case, initial))
        with patch("pathfinding.find_path", wraps=find_path) as wrapped:
            result = optimize(case, initial)
        self.assertTrue(wrapped.call_count)
        self.assertTrue(all(call.args[0]["events"] == [] for call in wrapped.call_args_list))
        self.assertEqual((case, initial), snapshots)
        self.assertEqual(optimize(planning, initial), result)
        self.assertIs(optimize(planning, initial, max_candidates=0), initial)

    def test_cache_is_local_to_snapshot_and_tracks_period_and_graph_changes(self):
        case = case_named("edge_single_transfer")
        initial = transfer_plan()
        calls = []

        def observed(snapshot, origin, destination, **kwargs):
            result = find_path(snapshot, origin, destination, **kwargs)
            calls.append((snapshot, origin, destination, result))
            return result

        with patch("pathfinding.find_path", side_effect=observed):
            optimize(case, initial)
            case["period"] = "evening"
            optimize(case, initial)
            next(edge for edge in case["edges"] if edge["id"] == "X_C")["distance_km"] = 2.2
            optimize(case, initial)
        counts = Counter((id(c), a, b) for c, a, b, _ in calls)
        self.assertTrue(all(count == 1 for count in counts.values()))
        results = [(c["period"], result.travel_minutes, result.distance_km)
                   for c, a, b, result in calls if (a, b) == ("A", "D")]
        self.assertEqual([r[:2] for r in results], [("morning", 4), ("evening", 8), ("evening", 8)])
        for observed_result, distance in zip(results, (2, 3.4, 4.4)):
            self.assertAlmostEqual(observed_result[2], distance)

    def test_team_wrapper_cache_distinguishes_closures_and_periods(self):
        case = case_named("edge_single_transfer")
        open_path = find_path(case, "A", "D")
        detour = find_path(case, "A", "D", closed_edges={"X_D"})
        self.assertEqual(open_path.edge_ids, ("A_X", "X_D"))
        self.assertEqual(detour.edge_ids, ("A_X", "X_C", "C_D"))
        self.assertIs(find_path(case, "A", "D"), open_path)
        case["period"] = "evening"
        self.assertEqual(find_path(case, "A", "D"), detour)

    def test_roundoff_in_distance_does_not_override_makespan(self):
        baseline = RouteMetrics(7.14, 7.9, 0)
        slower = RouteMetrics(9.84, 7.899999999999999, 0)
        self.assertFalse(slower.improves(baseline))
        self.assertTrue(baseline.improves(slower))


if __name__ == "__main__":
    unittest.main()
