"""Tests against the team's allocator and reproducible local graph scenarios."""

import heapq
import unittest
from copy import deepcopy
from functools import lru_cache

from allocation import Solution, Van, _make_instance, allocate, validate
from optimization import evaluate_solution, optimize_allocation as optimize


def _stop(station, delta):
    return {"station": station, "delta": delta}


def _solution(*routes):
    vans = [Van(vid, None, route=route) for vid, route in enumerate(routes)]
    return Solution({van.id: van.route for van in vans}, vans, {})


def _graph_case(scooters, vans, traffic):
    """Directed 8 by 8 grid with independent edge time and distance."""
    edges = [[] for _ in range(64)]
    for node in range(64):
        row, col = divmod(node, 8)
        for nr, nc in ((row, col + 1), (row + 1, col), (row, col - 1), (row - 1, col)):
            if not (0 <= nr < 8 and 0 <= nc < 8):
                continue
            neighbor = nr * 8 + nc
            if traffic and (node, neighbor) in {(9, 10), (27, 35), (43, 42)}:
                continue
            distance = 1 + (min(node, neighbor) * 7) % 4
            time = distance * (1 + (node * 7 + neighbor * 5) % 4)
            if traffic and 2 <= nr <= 4:
                time *= 3
            edges[node].append((neighbor, time, distance))

    @lru_cache(maxsize=None)
    def paths(source):
        costs = {source: (0, 0)}
        queue = [(0, 0, source)]
        while queue:
            time, distance, node = heapq.heappop(queue)
            if costs[node] != (time, distance):
                continue
            for neighbor, edge_time, edge_distance in edges[node]:
                candidate = time + edge_time, distance + edge_distance
                if candidate < costs.get(neighbor, (float("inf"), float("inf"))):
                    costs[neighbor] = candidate
                    heapq.heappush(queue, (*candidate, neighbor))
        return costs

    def leg_cost(source, destination, departure):
        return paths(source).get(destination)

    current = dict.fromkeys(range(64), 0)
    target = current.copy()
    for i in range(scooters // 5):
        station = i // 8 * 8 + i % 8
        current[station] += 5
        target[63 - station] += 5
    starts = [i * 63 // (vans - 1) for i in range(vans)]
    return current, target, starts, leg_cost


class OptimizationTests(unittest.TestCase):
    def assert_valid(self, sol, current, target, starts, cost):
        self.assertTrue(validate(sol, current, target, starts, 10))
        metrics = evaluate_solution(sol, current, target, starts, 10, cost)
        self.assertIsNotNone(metrics)
        self.assertFalse(sol.leftover)
        self.assertAlmostEqual(sol.makespan, metrics.makespan)
        self.assertAlmostEqual(sol.total_time, metrics.total_time)
        for van in sol.vans:
            self.assertIs(van.route, sol.plan[van.id])
        return metrics

    def test_empty_routes(self):
        for starts in ([], ["A", "B"]):
            sol = allocate({}, {}, starts, 10, lambda a, b: 0)
            cost = lambda a, b, departure: self.fail("An empty route has no legs")
            self.assertIs(optimize(sol, {}, {}, starts, 10, cost), sol)
            self.assertEqual(self.assert_valid(sol, {}, {}, starts, cost).total_distance, 0)

    def test_one_van_at_exact_capacity_no_improvement(self):
        current, target, starts = {"A": 10, "B": 0}, {"A": 0, "B": 10}, ["A"]
        sol = allocate(current, target, starts, 10, lambda a, b: 0 if a == b else 2)
        cost = lambda a, b, departure: (0, 0) if a == b else (2, 7)
        self.assertEqual(sol.plan[0], [_stop("A", 10), _stop("B", -10)])
        self.assertIs(optimize(sol, current, target, starts, 10, cost), sol)
        metrics = self.assert_valid(sol, current, target, starts, cost)
        self.assertEqual((metrics.makespan, metrics.total_distance), (2, 7))

    def test_invalid_load_or_station_stock(self):
        cases = [
            ([_stop("B", -10), _stop("A", 10)], {"A": 10, "B": 0}, {"B": 10}),
            ([_stop("A", 11), _stop("B", -11)], {"A": 11, "B": 0}, {"B": 11}),
            ([_stop("A", 10), _stop("B", -10)], {"A": 9, "B": 0}, {"B": 9}),
        ]
        for route, current, target in cases:
            with self.subTest(route=route, current=current):
                sol = _solution(route)
                cost = lambda a, b, t: (1, 1)
                self.assertIsNone(evaluate_solution(sol, current, target, ["A"], 10, cost))
                with self.assertRaises(ValueError):
                    optimize(sol, current, target, ["A"], 10, cost)

    def test_unreachable_and_cache_reset(self):
        current, target, starts = {"A": 10, "B": 0}, {"A": 0, "B": 10}, ["A"]
        sol = allocate(current, target, starts, 10, lambda a, b: float(a != b))
        closed = set()

        def cost(a, b, departure):
            return None if (a, b) in closed else (float(a != b), float(a != b))

        self.assertIs(optimize(sol, current, target, starts, 10, cost), sol)
        closed.add(("A", "B"))
        self.assertIsNone(evaluate_solution(sol, current, target, starts, 10, cost))
        with self.assertRaisesRegex(ValueError, "infeasible on this graph"):
            optimize(sol, current, target, starts, 10, cost)

    def test_directed_reordering_and_original_preserved(self):
        current = {"A": 10, "B": 0, "C": 10, "D": 0}
        target = {"A": 0, "B": 10, "C": 0, "D": 10}
        starts = ["start"]
        sol = _solution([_stop("A", 10), _stop("B", -10), _stop("C", 10), _stop("D", -10)])
        snapshot = deepcopy(sol)
        fast_legs = {("start", "C"), ("C", "B"), ("B", "A"), ("A", "D")}

        def cost(a, b, departure):
            return (1, 1) if (a, b) in fast_legs else (2, 9)

        result = optimize(sol, current, target, starts, 10, cost)
        metrics = self.assert_valid(result, current, target, starts, cost)
        self.assertEqual(metrics.objective, (4, 4))
        self.assertEqual(sol, snapshot)
        result.plan[0][0]["delta"] = 1
        self.assertEqual(sol, snapshot)

    def test_redistribution_to_idle_van_with_time_dependent_cost(self):
        current, target, starts = {"A": 10, "B": 0}, {"A": 0, "B": 10}, ["far", "A"]
        sol = _solution([_stop("A", 10), _stop("B", -10)], [])

        def cost(a, b, departure):
            if a == b:
                return 0, 0
            if a == "far":
                return 5, 5
            return (4, 9) if departure >= 5 else (2, 3)

        result = optimize(sol, current, target, starts, 10, cost, time_dependent=True)
        self.assertEqual(result.plan, {0: [], 1: sol.plan[0]})
        self.assertEqual(self.assert_valid(result, current, target, starts, cost).objective, (3, 2))

    def test_team_euclidean_self_test_cases(self):
        for seed in range(50):
            with self.subTest(seed=seed):
                current, target, starts, dist = _make_instance(
                    15 + seed % 10, 150 + seed % 51, 2 + seed % 4, seed,
                )
                cost = lambda a, b, departure: (dist(a, b), dist(a, b))
                sol = allocate(current, target, starts, 10, dist)
                before = self.assert_valid(sol, current, target, starts, cost)
                result = optimize(sol, current, target, starts, 10, cost, max_candidates=5_000)
                after = self.assert_valid(result, current, target, starts, cost)
                self.assertFalse(before.improves(after))

    def test_large_directed_graph_cases(self):
        for scooters, vans, traffic in ((150, 3, False), (200, 5, True)):
            with self.subTest(scooters=scooters, vans=vans, traffic=traffic):
                current, target, starts, cost = _graph_case(scooters, vans, traffic)
                sol = allocate(current, target, starts, 10, lambda a, b: cost(a, b, 0)[0])
                before = self.assert_valid(sol, current, target, starts, cost)
                result = optimize(sol, current, target, starts, 10, cost)
                after = self.assert_valid(result, current, target, starts, cost)
                self.assertLess(after.total_distance, before.total_distance)


class BenchmarkInterfaceTests(unittest.TestCase):
    def setUp(self):
        from benchmarks_v2.benchmark import read_json

        self.case = read_json("benchmarks_v2/cases/edge_closure_detour.json")

    def test_pipeline_with_shared_json_allocator_and_optimizer(self):
        from benchmarks_v2.benchmark import evaluate, greedy
        from main import solve

        def simulation_double(case, plan):
            replay = evaluate(case, plan)
            routes = []
            for route in replay["routes"]:
                offset = 0
                stops = []
                for visit in route["visits"]:
                    end = visit["edges_traversed"]
                    stops.append({
                        "station_id": visit["station_id"],
                        "pickup": visit["pickup"],
                        "drop": visit["drop"],
                        "edge_ids": route["edge_ids"][offset:end],
                    })
                    offset = end
                routes.append({"truck_id": route["truck_id"], "stops": stops})
            return {"routes": routes}, {"reroutes": []}

        solution, _, result = solve(
            self.case, allocator=greedy, simulator=simulation_double,
        )
        self.assertTrue(result["complete"])
        self.assertTrue(all(
            "edge_ids" in stop for route in solution["routes"] for stop in route["stops"]
        ))

    def test_planning_is_independent_of_future_closures_and_preserves_input(self):
        from benchmarks_v2.benchmark import evaluate, greedy
        from optimization import optimize as optimize_case

        planning = {**self.case, "events": []}
        initial = greedy(planning)
        case_snapshot, initial_snapshot = deepcopy(self.case), deepcopy(initial)
        result = optimize_case(self.case, initial)
        self.assertEqual(result, optimize_case(planning, initial))
        self.assertEqual((self.case, initial), (case_snapshot, initial_snapshot))
        self.assertTrue(evaluate(planning, result)["complete"])
        self.assertIs(optimize_case(planning, initial, max_candidates=0), initial)

    def test_default_search_improves_distance_under_fixed_makespan_cap(self):
        from benchmarks_v2.benchmark import EPS, evaluate, greedy, read_json
        from optimization import optimize as optimize_case

        case = read_json("benchmarks_v2/cases/medium_evening_s79.json")
        planning = {**case, "events": []}
        initial = greedy(planning)
        baseline = evaluate(planning, initial)
        result = optimize_case(case, initial)
        optimized = evaluate(planning, result)

        self.assertTrue(optimized["complete"])
        self.assertEqual(optimized["final_stock"], baseline["final_stock"])
        self.assertLess(optimized["distance_km"], baseline["distance_km"])
        self.assertLessEqual(
            optimized["makespan_minutes"], baseline["makespan_minutes"] * 1.05 + EPS,
        )

    def test_roundoff_in_distance_does_not_override_makespan(self):
        from optimization import RouteMetrics

        baseline = RouteMetrics(7.14, 7.9, 0)
        slower = RouteMetrics(9.84, 7.899999999999999, 0)
        self.assertFalse(slower.improves(baseline))
        self.assertTrue(baseline.improves(slower))

    def test_optimizer_enforces_deadline(self):
        from benchmarks_v2.benchmark import greedy
        from optimization import optimize as optimize_case

        planning = {**self.case, "events": []}
        solution = greedy(planning)
        planning["deadline_minutes"] = 0.1
        with self.assertRaisesRegex(ValueError, "infeasible on this graph"):
            optimize_case(planning, solution)

    def test_drop_must_precede_pickup_at_a_combined_stop(self):
        from benchmarks_v2.benchmark import RoadGraph, greedy
        from optimization import optimize as optimize_case

        planning = {**self.case, "events": []}
        initial = greedy(planning)
        first = next(route["stops"][0] for route in initial["routes"] if route["stops"])
        first["pickup"] += 1
        first["drop"] = 1
        with self.assertRaisesRegex(ValueError, "infeasible on this graph"):
            optimize_case(planning, initial, path=RoadGraph(planning).path)


if __name__ == "__main__":
    unittest.main()
