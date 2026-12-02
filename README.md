# Smart Scooter Rebalancing and Routing

Introduction to Artificial Intelligence — Fall 2026  
Innopolis University Hackathon

## Project Overview

An intelligent system for redistributing shared electric scooters using multiple vans, optimizing transportation routes, and dynamically replanning paths in response to road closures.

## Project Structure

| Module | Responsibility |
|---|---|
| `allocation.py` | Initial feasible allocation plan |
| `optimization.py` | Heuristic route and allocation optimization |
| `pathfinding.py` | Pathfinding in a weighted directed graph |
| `simulation.py` | Simulation, dynamic replanning and rerouting logs |
| `main.py` | Integration, input/output and evaluation |
| `benchmarks_v2/` | Shared benchmark suite |
| `vizualizator.html` | Shared visualization tool |

## Objectives

- Resolve all scooter imbalances.
- Respect van capacity and station stock constraints.
- Minimize total traveled distance.
- Complete transportation within the deadline.
- Handle dynamic road closures.

## Development Rules

- Use Python 3.
- Work in separate feature branches.
- Follow the agreed module interfaces.
- Do not modify the shared benchmark cases or evaluator.
- Use explicit `edge_ids` in final solutions.
- Each team member is responsible for documenting and explaining their chosen algorithm.

## Evaluation Metrics

- Total distance (km)
- Makespan (minutes)
- Unmet target
- Solution completeness
- Number of rerouting events

## Shared Resources

The benchmark suite and visualizer are shared resources developed by other hackathon teams.

## Status

Under development.
