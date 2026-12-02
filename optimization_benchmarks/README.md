# Optimization benchmark

The team run uses `allocate(case)`, `validate(case, solution)`, and
`pathfinding.find_path` from the team modules. Use allocation snapshot
`55eb1d2` and the pathfinding implementation in main snapshot `ff2d927`.
From the repository root:

```bash
PYTHONHASHSEED=0 python -m unittest -v test_optimization
python -m unittest discover -s benchmarks_v2 -p 'test_*.py' -v
PYTHONHASHSEED=0 python optimization_benchmarks/benchmark_optimization.py \
  --output optimization_benchmarks/benchmark_results_team.csv --workers 2
```

## Paired protocol

The script checks every input against the shared manifest. Both allocation
and optimization receive the same planning case with an empty event list.
The 5% bound uses the initial makespan on that snapshot, subject to the case
deadline. The optimizer plans with the shared `find_path` wrapper and the
case's traffic period.

The measured replay builds explicit `edge_ids` for both plans with the same
team pathfinder. It discards precomputed edges from either plan and checks
for announced closures at each node before choosing the next edge.
The shared evaluator and the independent allocator validator check the
resulting routes. The script also compares them with the shared evaluator's
automatic routing for each measured plan.

## Closure awareness

The team allocator looks ahead at closure times along a prospective leg if
given the full event list. The optimizer deliberately hides future events.
The primary comparison therefore hides future events from both. The
`future_aware_*` columns separately measure the allocator when it receives
the original event list. These columns use the same dynamic replay for
consistent measurement.

## Historical reproduction

`allocation_snapshot.py` and `benchmark_results.csv` are the original
experiment. The new run writes `benchmark_results_team.csv`.
Reproduce the original with its matching optimizer and benchmark script
from feature snapshot `b0e6cfc` or the nested historical release in the
full archive.

## Team-run results

Total distance and mean makespan on the 1,000 cases: 44,890.25 → 39,630.93 km (−11.72%), 35.29 → 33.45 min (−5.21%).
Both sides completed every case by its deadline. The planning cap held
in every case. The replay exceeded +5% against the matching initial
replay in 58 cases. Providing future events to allocation changed
the stop plan in 453 cases.
