# Dynamic Scooter Rebalancing — Intro to AI Hackathon

A modular Python solver for redistributing scooters from surplus stations to deficit stations using capacity-constrained vans on a directed, weighted road graph. The primary objective is to reduce total driving distance while respecting station stocks, vehicle capacity, deadlines and road closures. We also report makespan, the time when the last van finishes its route.

## Architecture

```text
Case JSON -> main.py (validate input; hide future events from planning)
          -> allocation.py   (initial station-stop plan)
          -> optimization.py (improve station-stop plan)
          -> simulation.py   (execute and replan as closures occur)
          -> official evaluator (validate explicit paths and compute metrics)
          -> solution.json + reroutes.json + evaluation.json

pathfinding.py supplies travel costs and paths to all three algorithm stages.
```

| Module | Method / responsibility |
| --- | --- |
| `allocation.py` | Capacity-aware greedy heuristic; assigns pickup/drop quantities and stop order using fastest feasible paths. |
| `optimization.py` | Hill Climbing over route reversals, stop relocation, route swaps and zero-net-load segment transfers. Minimizes distance with a planned makespan growth limit of 5% over the initial plan and the case deadline. Candidate budget: 5,000 by default. |
| `pathfinding.py` | Cached Dijkstra / uniform-cost search on directed roads; fastest path by default, with distance as a tie-breaker; also supports distance-first search. |
| `simulation.py` | Event-driven simulation using a priority queue; applies closures at their scheduled times and recalculates affected remaining paths at nodes. |
| `main.py` | Integration, interface adaptation, input/output and independent evaluation. |
| `test_integration.py` | Isolated interface tests and real-pipeline edge-case tests. |
| `run_benchmarks.py` | Batch evaluation, metrics, errors and reproducibility metadata. |
| `analyze_results.py` | Grouped statistics, paired comparisons and charts. |
| `benchmarks_v2/` | Shared benchmark cases, reference greedy solver and independent evaluator. |
| `vizualizator.html` | Shared browser-based visualizer; see `VIZUALIZATOR_GUIDE.md`. |

Allocation and optimization receive a copy of the input without future closure events. Simulation receives the original event schedule and applies closures as time advances. A van already travelling along an edge may finish that edge. Final solutions must supply `edge_ids` for every leg, including an empty list for a stop at the current node. Station IDs and road-node IDs are distinct. The solver does not require vans to return to a depot.

## Setup

Run commands from the repository root. Use Python 3.10 or later (the solver and tests use the standard library). Install the optional plotting dependency to generate charts:

```sh
python -m pip install -r requirements.txt
```

## Run one scenario

```sh
python main.py benchmarks_v2/cases/edge_closure_detour.json
```

The team solver writes `solution.json`, `reroutes.json` and `evaluation.json` under `outputs/team/edge_closure_detour/`. The CLI reports completion, distance, makespan, unmet target and logged reroutes. A nonzero exit code indicates an error or incomplete solution.

To run the shared reference greedy instead:

```sh
python main.py benchmarks_v2/cases/edge_closure_detour.json --reference
```

Reference outputs are written under `outputs/reference/edge_closure_detour/`. This single-case reference mode uses automatic paths, not the team's router.

## Live demo

1. Run the team command above (without `--reference`).
2. Open `vizualizator.html` in a browser.
3. Load `benchmarks_v2/cases/edge_closure_detour.json` as Case JSON.
4. Load `outputs/team/edge_closure_detour/solution.json` as Solution JSON and `outputs/team/edge_closure_detour/reroutes.json` as the optional reroute log.
5. Play the animation and inspect the closure, changed path and final metrics.

The visualizer replays a computed solution; Python performs the actual planning and replanning. The evaluator checks road legality and feasibility; the reroute log and demonstration provide additional evidence of reactive replanning.

## Tests

```sh
python -m unittest discover -s benchmarks_v2 -p "test_*.py" -v
python -m unittest test_integration -v
python -m unittest discover -v
```

The first command runs shared evaluator tests; the second checks integration; the third discovers root-level team tests. Real-pipeline tests are skipped if team modules are missing, so skipped tests are not evidence of a successful full integration.

## Benchmark and analysis

The shared dataset contains 1,000 cases: 9 edge, 331 easy, 330 medium and 330 hard. Start with the edge cases in a separate output directory so they cannot overwrite the full experiment:

```sh
python run_benchmarks.py --mode compare --pattern "edge*.json" --output-dir results/edge_check
python analyze_results.py --input results/edge_check/compare/metrics.csv
```

Then run the complete corpus and generate the analysis:

```sh
python run_benchmarks.py --mode compare
python analyze_results.py
```

The main comparison uses explicit road paths for both methods. The reference solver's automatic replay is converted to explicit routes and re-evaluated to verify that completion, distance and makespan are preserved. The evaluator is not modified. Completion is reported over all attempted cases; distance and makespan improvements are calculated only over matching cases successfully completed by both methods. The reference greedy is a heuristic baseline, not a proven optimum.

Outputs in `results/compare/`:

- `metrics.csv`: one row per case and method, including errors, incomplete solutions, runtime and logged reroutes.
- `summary.json`: completion, aggregate metrics and paired reductions.
- `run_metadata.json`: Git revision (if available), source/case hashes and execution environment.
- `analysis/`: `method_summary.csv`, `paired_comparison.csv`, `analysis_summary.json` and PNG charts.

Use `--save-solutions` if individual solution JSONs are required; use `--no-plots` with the analysis script to generate statistics without Matplotlib. For rerouting counts, use `logged_reroutes`, not the official evaluator's automatic-rerouting counter for explicit paths. Runtime includes evaluation and the reference path conversion; it is not a pure algorithm-runtime comparison.

Final comparison figures must be taken from a reproducible run on the final integrated revision, not preliminary local experiments.

## Limitations

Greedy allocation and Hill Climbing do not guarantee global optimality or success on arbitrary inputs. The optimization makespan bound applies to the static planning snapshot, not the actual post-closure execution. The simulator replans roads to the next planned stop rather than reallocating scooter tasks between vans when a road becomes unreachable. Incomplete or invalid solutions must be reported, not discarded from completion statistics.

## Contributions

| Team member | Responsibilities |
| --- | --- |
| Leilia | Team coordination, architecture/UML, integration, integration tests, benchmark and analysis infrastructure, repository management. |
| Racha | Greedy allocation and allocation tests. |
| Vika | Hill Climbing optimization and optimization tests. |
| Liubov | Dijkstra pathfinding, final testing, benchmark execution and results analysis. |
| Timur | Event-driven simulation, dynamic rerouting and live demo. |

## Acknowledgements

The shared `benchmarks_v2` dataset, evaluator, reference greedy and browser visualizer are reused external team/course resources. Their original authors should be credited explicitly in the final submission. See `uniform_rules_for_everyone.txt` and `VIZUALIZATOR_GUIDE.md` for the shared comparison conventions and visualization instructions.
