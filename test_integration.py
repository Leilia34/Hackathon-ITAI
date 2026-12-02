"""Integration tests with the official evaluator and isolated test doubles."""

from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from benchmarks_v2.benchmark import evaluate, greedy
from main import main, normalize_simulation_result, read_json, solve, solve_reference

ROOT = Path(__file__).resolve().parent
CASE = ROOT / "benchmarks_v2/cases/edge_closure_detour.json"


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.case = read_json(CASE)

    def test_reference(self):
        _, log, result = solve_reference(self.case)
        self.assertTrue(result["complete"])
        self.assertAlmostEqual(result["distance_km"], 4.9)
        self.assertAlmostEqual(result["makespan_minutes"], 8)
        self.assertEqual(len(log["reroutes"]), 1)

    def test_pipeline(self):
        calls = []

        def allocation(case):
            calls.append("allocation")
            self.assertEqual(case["events"], [])
            return greedy(case)

        def optimization(case, solution):
            calls.append("optimization")
            self.assertEqual(case["events"], [])
            return solution

        def simulation(case, solution):
            # Test double only: convert the evaluator's replay into explicit legs.
            calls.append("simulation")
            self.assertTrue(case["events"])
            result = evaluate(case, solution)
            routes = []
            for route in result["routes"]:
                stops = []
                offset = 0
                for visit in route["visits"]:
                    end = visit["edges_traversed"]
                    stops.append({"station_id": visit["station_id"],
                                  "pickup": visit["pickup"], "drop": visit["drop"],
                                  "edge_ids": route["edge_ids"][offset:end]})
                    offset = end
                routes.append({"truck_id": route["truck_id"], "stops": stops})
            return {"routes": routes}, {"reroutes": []}

        _, _, result = solve(self.case, allocator=allocation,
                             optimizer=optimization, simulator=simulation)
        self.assertEqual(calls, ["allocation", "optimization", "simulation"])
        self.assertTrue(result["complete"])
        self.assertAlmostEqual(result["distance_km"], 4.9)

    def test_missing_explicit_paths(self):
        with self.assertRaisesRegex(ValueError, "missing edge_ids"):
            solve(self.case, allocator=greedy, optimizer=lambda c, s: s,
                  simulator=lambda c, s: (s, {"reroutes": []}))

    def test_simulation_return_formats(self):
        solution = {"routes": []}
        for result in (
            {"solution": solution, "reroutes": [], "metrics": {}},
            (solution, []),
            (solution, {"reroutes": []}),
        ):
            with self.subTest(result=result):
                self.assertEqual(normalize_simulation_result(result),
                                 (solution, {"reroutes": []}))

    def test_bad_simulation_return(self):
        with self.assertRaises(ValueError):
            normalize_simulation_result(({"routes": []}, {"wrong": []}))

    def test_reference_cli_outputs(self):
        with TemporaryDirectory() as folder:
            self.assertEqual(main([str(CASE), "--reference", "--output-dir", folder]), 0)
            output = Path(folder) / "reference" / CASE.stem
            for filename in ("solution.json", "reroutes.json", "evaluation.json"):
                self.assertTrue((output / filename).is_file())
            self.assertTrue(read_json(output / "evaluation.json")["complete"])

    def test_incomplete_is_reported(self):
        _, _, result = solve(self.case, allocator=lambda c: {"routes": []},
                             optimizer=lambda c, s: s,
                             simulator=lambda c, s: (s, {"reroutes": []}))
        self.assertFalse(result["complete"])


@unittest.skipUnless(all(find_spec(m) is not None for m in
                         ("allocation", "optimization", "pathfinding", "simulation")),
                     "Team modules not yet installed")
class TeamPipelineTests(unittest.TestCase):
    def test_real_team_edge_cases(self):
        for path in sorted(CASE.parent.glob("edge*.json")):
            with self.subTest(case=path.name):
                _, log, result = solve(read_json(path))
                self.assertTrue(result["complete"])
                self.assertEqual(result["unmet_target"], 0)
                self.assertIsInstance(log["reroutes"], list)

    def test_real_team_dynamic_detour(self):
        _, log, result = solve(read_json(CASE))
        self.assertTrue(result["complete"])
        self.assertAlmostEqual(result["distance_km"], 4.9)
        self.assertAlmostEqual(result["makespan_minutes"], 8)
        self.assertEqual(len(log["reroutes"]), 1)
        reroute = log["reroutes"][0]
        self.assertEqual(reroute["node_id"], "X")
        self.assertAlmostEqual(reroute["at_minute"], 2.0)
        self.assertEqual(reroute["new_edge_ids"], ["X_C", "C_D"])


if __name__ == "__main__":
    unittest.main()
