"""simulation.py - van movement, closures, dynamic replanning, reroute log.

Replays a stop plan in time order exactly like benchmarks_v2/benchmark.py
(same event ordering, same closure rule), but chooses the roads itself and
returns a solution with explicit edge_ids plus a reroute log.

Pathfinding is injectable:
    find_path(case, source, target, closed) -> (edge_ids, minutes, km) | None
Replace `fastest_path` with pathfinding.py's function when it is ready.
"""
import json
import math
import sys
from collections import defaultdict
from heapq import heappop, heappush

EPS = 1e-9


# --------------------------------------------------------------------------
# Temporary pathfinding stub (same tie-breaking as the evaluator's router)
# --------------------------------------------------------------------------
def fastest_path(case, source, target, closed=frozenset()):
    """Uniform-Cost Search: expands the cheapest node first by g(n) = travel
    minutes (ties broken by km), skipping closed edges. Returns
    (edge_ids, minutes, km) or None if the target is unreachable."""
    period = case["period"]
    outgoing = defaultdict(list)
    for e in case["edges"]:
        outgoing[e["from"]].append(e)
    queue = [(0.0, 0.0, source)]
    best = {source: (0.0, 0.0)}
    parent = {}
    while queue:
        minutes, km, node = heappop(queue)
        if (minutes, km) != best[node]:
            continue
        if node == target:
            route = []
            while node != source:
                edge = parent[node]
                route.append(edge["id"])
                node = edge["from"]
            return tuple(reversed(route)), minutes, km
        for e in outgoing[node]:
            if e["id"] in closed:
                continue
            nxt = e["to"]
            cost = (minutes + e["travel_minutes"][period], km + e["distance_km"])
            if cost < best.get(nxt, (math.inf, math.inf)):
                best[nxt] = cost
                parent[nxt] = e
                heappush(queue, (*cost, nxt))
    return None


# --------------------------------------------------------------------------
# Simulation
# --------------------------------------------------------------------------
def simulate(case, plan, find_path=fastest_path):
    """plan = {"routes": [{"truck_id":..., "stops":[{station_id,pickup,drop}]}]}
    Returns dict: solution, reroutes, metrics."""
    period = case["period"]
    deadline = case["deadline_minutes"]
    edges = {e["id"]: e for e in case["edges"]}
    stations = {s["id"]: s for s in case["stations"]}
    trucks = {t["id"]: t for t in case["trucks"]}
    plans = {r["truck_id"]: r.get("stops", []) for r in plan["routes"]}
    stock = {sid: s["available"] for sid, s in stations.items()}

    states, heap = {}, []
    for tid, t in trucks.items():
        states[tid] = {"node": t["start_node_id"], "load": t["initial_load"],
                       "km": 0.0, "minutes": 0.0, "idx": 0,
                       "route": None,      # remaining planned edges of current leg
                       "leg": [],          # edges actually driven on current leg
                       "out": [], "unserved": []}
        heappush(heap, (0.0, tid))

    events = sorted(case["events"], key=lambda ev: ev["at_minute"])
    closed, next_ev = set(), 0
    reroutes = []

    while heap:
        minute, tid = heappop(heap)
        while next_ev < len(events) and events[next_ev]["at_minute"] <= minute + EPS:
            closed.update(events[next_ev]["edge_ids"])
            next_ev += 1
        st = states[tid]
        st["minutes"] = minute
        stops = plans.get(tid, [])

        while st["idx"] < len(stops):
            stop = stops[st["idx"]]
            sid = stop["station_id"]
            target = stations[sid]["node_id"]
            cur = st["node"]

            if cur != target:
                route, replanned, hit, old = st["route"], False, [], None
                if route is not None:
                    hit = sorted(closed.intersection(route))
                    if hit:
                        old, route, replanned = list(route), None, True
                if route is None:
                    found = find_path(case, cur, target, frozenset(closed))
                    if found is None:
                        st["unserved"] = [s["station_id"] for s in stops[st["idx"]:]]
                        break
                    route = list(found[0])
                    if replanned:
                        reroutes.append({
                            "at_minute": round(minute, 6), "truck_id": tid,
                            "node_id": cur, "station_id": sid,
                            "closed_edge_ids": hit,
                            "old_edge_ids": old, "new_edge_ids": list(route)})
                edge = edges[route[0]]
                if edge["from"] != cur or edge["id"] in closed:
                    raise ValueError(f"{tid}: bad path edge {edge['id']} at minute {minute:g}")
                arrival = minute + edge["travel_minutes"][period]
                if arrival > deadline + EPS:
                    raise ValueError(f"{tid}: deadline exceeded")
                st["leg"].append(edge["id"])
                st["km"] += edge["distance_km"]
                st["node"] = edge["to"]
                st["route"] = route[1:]
                heappush(heap, (arrival, tid))
                break

            # at the stop's node: drop first, then pickup (zero time)
            pickup, drop = stop.get("pickup", 0), stop.get("drop", 0)
            if drop > st["load"] or pickup > stock[sid] + drop:
                raise ValueError(f"{tid}: insufficient stock or load at {sid}")
            load = st["load"] - drop + pickup
            if load > trucks[tid]["capacity"]:
                raise ValueError(f"{tid}: capacity exceeded")
            stock[sid] += drop - pickup
            st["load"] = load
            out_stop = {"station_id": sid, "edge_ids": st["leg"]}
            if pickup:
                out_stop["pickup"] = pickup
            if drop:
                out_stop["drop"] = drop
            st["out"].append(out_stop)
            st["idx"] += 1
            st["leg"], st["route"] = [], None

    unmet = sum(max(0, s["target"] - stock[sid]) for sid, s in stations.items())
    solution = {"routes": [{"truck_id": tid, "stops": st["out"]}
                           for tid, st in states.items() if st["out"]]}
    metrics = {
        "unmet_target": unmet,
        "distance_km": sum(s["km"] for s in states.values()),
        "makespan_minutes": max(s["minutes"] for s in states.values()),
        "reroute_count": len(reroutes),
        "unserved": {t: s["unserved"] for t, s in states.items() if s["unserved"]},
        "complete": unmet == 0 and all(not s["unserved"] and s["load"] == 0
                                       for s in states.values()),
    }
    return {"solution": solution, "reroutes": reroutes, "metrics": metrics}


def write_outputs(result, solution_path):
    with open(solution_path, "w", encoding="utf-8") as f:
        json.dump(result["solution"], f, ensure_ascii=False, indent=2)
    log_path = solution_path[:-5] + ".reroutes.json" if solution_path.endswith(".json") \
        else solution_path + ".reroutes.json"
    with open(log_path, "w", encoding="utf-8") as f:
        json.dump({"reroutes": result["reroutes"]}, f, ensure_ascii=False, indent=2)
    return log_path


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("usage: python simulation.py <case.json> <stop_plan.json> <out_solution.json>")
    with open(sys.argv[1], encoding="utf-8") as f:
        case = json.load(f)
    with open(sys.argv[2], encoding="utf-8") as f:
        plan = json.load(f)
    res = simulate(case, plan)
    log = write_outputs(res, sys.argv[3])
    print(json.dumps(res["metrics"], indent=2))
    print("wrote", sys.argv[3], "and", log)
