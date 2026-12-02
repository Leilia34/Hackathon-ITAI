# Optimization benchmark reproduction

This experiment uses the original allocation implementation saved as `allocation_snapshot.py` (five-argument interface), not the evolving team `allocation.py`. The benchmark script adapts it to JSON and uses the root `optimization.py` from PR #8 and the shared `benchmarks_v2` evaluator and cases. Keep this folder in the repository root.

Run from the repository root (Python 3.12, standard library only):

```powershell
$env:PYTHONHASHSEED = "0"
python optimization_benchmarks/benchmark_optimization.py --output optimization_benchmarks/reproduced_results.csv --workers 2
```

For a quick check, add `--limit 5`. On Linux/macOS, set `PYTHONHASHSEED=0` before the command instead.

The committed `benchmark_results.csv` records the original 1,000-case experiment: total distance 44,945.34 to 39,680.05 km (-11.71%); average makespan 35.31 to 33.45 min (-5.28%). The forecast uses no future road closures; both plans are evaluated against the same events. The 5% cap applies to predicted makespan, not actual makespan after closures (59 cases exceeded the latter). All 1,000 cases completed within deadlines according to the original experiment. Runtime may differ by machine.

These are stop-plan experiments with the reference evaluator's automatic routing, not a full integration test with the final team pathfinding and simulation. The historical allocation snapshot is included for reproducibility only. Later changes to the root optimizer or shared evaluator may change results; use the PR #8 optimizer and the original benchmark version for an exact comparison. Case hashes are checked against the manifest.
