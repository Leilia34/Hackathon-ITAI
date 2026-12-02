
from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field

EPS = 1e-9


# Path finding (built-in fallback with the UML signature)
@dataclass(frozen=True)
class PathResult:
    edge_ids: tuple
    distance_km: float
    travel_minutes: float


def _make_fallback_finder(case):
    period = case["period"]
    outgoing = {}
    for edge in sorted(case["edges"], key=lambda e: e["id"]):
        outgoing.setdefault(edge["from"], []).append(edge)

    def find_path(case_, start, goal, closed_edges=frozenset(), cost_mode="time"):
        # cost_mode "time": fastest path (ties: shorter km); "distance": the opposite
        def cost(edge):
            minutes, km = edge["travel_minutes"][period], edge["distance_km"]
            return (minutes, km) if cost_mode == "time" else (km, minutes)

        best = {start: (0.0, 0.0)}
        parent = {}
        queue = [(0.0, 0.0, start)]
        while queue:
            a, b, node = heapq.heappop(queue)
            if (a, b) != best[node]:
                continue
            if node == goal:
                route = []
                while node != start:
                    edge = parent[node]
                    route.append(edge)
                    node = edge["from"]
                route.reverse()
                return PathResult(
                    tuple(e["id"] for e in route),
                    sum(e["distance_km"] for e in route),
                    sum(e["travel_minutes"][period] for e in route),
                )
            for edge in outgoing.get(node, ()):
                if edge["id"] in closed_edges:
                    continue
                ca, cb = cost(edge)
                new = (a + ca, b + cb)
                nxt = edge["to"]
                if new < best.get(nxt, (math.inf, math.inf)):
                    best[nxt] = new
                    parent[nxt] = edge
                    heapq.heappush(queue, (*new, nxt))
        return None

    return find_path


def _get_finder(case):
    try:  # team module, when it exists
        from pathfinding import find_path as team_find_path
        return team_find_path
    except ImportError:
        return _make_fallback_finder(case)

# Shared helper: legs that respect closure times
class _Legs:
    def __init__(self, case):
        self.case = case
        self.period = case["period"]
        self.deadline = case["deadline_minutes"]
        self.edges = {e["id"]: e for e in case["edges"]}
        self.node_of = {s["id"]: s["node_id"] for s in case["stations"]}
        self.events = sorted(case.get("events", []), key=lambda e: e["at_minute"])
        self.all_closable = {i for e in self.events for i in e["edge_ids"]}
        self._find = _get_finder(case)
        self._cache = {}

    def closed_at(self, minute):
        closed = set()
        for event in self.events:
            if event["at_minute"] <= minute + EPS:
                closed.update(event["edge_ids"])
        return frozenset(closed)

    def minutes(self, edge_id):
        return self.edges[edge_id]["travel_minutes"][self.period]

    def _first_closed_entry(self, edge_ids, start_minute):
        now = start_minute
        for edge_id in edge_ids:
            if edge_id in self.closed_at(now):
                return edge_id
            now += self.minutes(edge_id)
        return None

    def leg(self, start, goal, start_minute):
        """Fastest path that is open when it is entered, or None."""
        extra = frozenset()
        for _ in range(len(self.all_closable) + 2):
            closed = self.closed_at(start_minute) | extra
            key = (start, goal, closed)
            if key not in self._cache:
                self._cache[key] = self._find(self.case, start, goal, closed, "time")
            result = self._cache[key]
            if result is None:
                return None
            bad = self._first_closed_entry(result.edge_ids, start_minute)
            if bad is None:
                return result
            extra = extra | {bad}
        return None


# The allocation itself
def allocate(case):
    """Build an initial plan. Returns {"routes": [...]} (benchmark format)."""
    legs = _Legs(case)
    deadline = legs.deadline
    stations = sorted(s["id"] for s in case["stations"])  # deterministic order
    balance = {s["id"]: s["available"] - s["target"] for s in case["stations"]}
    vans = [
        {"id": t["id"], "node": t["start_node_id"], "load": t["initial_load"],
         "cap": t["capacity"], "time": 0.0, "stops": []}
        for t in sorted(case["trucks"], key=lambda t: t["id"])
    ]

    def reachable_deficit(node, minute):
        """Can a loaded van still reach some deficit station before the deadline?"""
        for sid in stations:
            if balance[sid] < 0:
                leg = legs.leg(node, legs.node_of[sid], minute)
                if leg is not None and minute + leg.travel_minutes <= deadline + EPS:
                    return True
        return False

    def best_move(van):
        best = None
        for sid in stations:
            delta = balance[sid]
            if delta > 0 and van["load"] < van["cap"]:
                kind, qty = "pickup", min(van["cap"] - van["load"], delta)
            elif delta < 0 and van["load"] > 0:
                kind, qty = "drop", min(van["load"], -delta)
            else:
                continue
            leg = legs.leg(van["node"], legs.node_of[sid], van["time"])
            if leg is None:
                continue  # no feasible path: skip this station
            arrival = van["time"] + leg.travel_minutes
            if arrival > deadline + EPS:
                continue  # would break deadline_minutes
            if kind == "pickup" and not reachable_deficit(legs.node_of[sid], arrival):
                continue  # picking up here could never be delivered in time
            key = (leg.travel_minutes, leg.distance_km, sid)
            if best is None or key < best[0]:
                best = (key, sid, kind, qty, leg, arrival)
        return best

    while True:
        options = []
        for van in vans:
            move = best_move(van)
            if move is not None:
                options.append((van["time"], van["id"], van, move))
        if not options:
            break
        _, _, van, (_, sid, kind, qty, leg, arrival) = min(options, key=lambda o: (o[0], o[1]))
        stop = {"station_id": sid, kind: qty, "edge_ids": list(leg.edge_ids)}
        van["stops"].append(stop)
        van["time"], van["node"] = arrival, legs.node_of[sid]
        if kind == "pickup":
            van["load"] += qty
            balance[sid] -= qty
        else:
            van["load"] -= qty
            balance[sid] += qty

    return {"routes": [{"truck_id": v["id"], "stops": v["stops"]} for v in vans if v["stops"]]}


# Validation (independent replay; incomplete plans are NOT valid)
@dataclass
class ValidationResult:
    feasible: bool                  # no rule is broken
    complete: bool                  # targets reached, all stops served, vans empty
    errors: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    @property
    def ok(self):                   # valid AND complete
        return self.feasible and self.complete


def validate(case, solution):
    legs = _Legs(case)
    stations = {s["id"]: s for s in case["stations"]}
    trucks = {t["id"]: t for t in case["trucks"]}
    errors = []

    def fail(message):
        errors.append(message)
        return ValidationResult(False, False, errors, {})

    if not isinstance(solution, dict) or set(solution) != {"routes"}:
        return fail("solution must contain only 'routes'")
    seen, timelines, unserved = set(), [], False
    for route in solution["routes"]:
        if set(route) != {"truck_id", "stops"}:
            return fail("route must contain only truck_id and stops")
        tid = route["truck_id"]
        if tid not in trucks or tid in seen:
            return fail(f"unknown or repeated truck {tid}")
        seen.add(tid)
        node, now, load, km = trucks[tid]["start_node_id"], 0.0, trucks[tid]["initial_load"], 0.0
        for index, stop in enumerate(route["stops"]):
            if set(stop) - {"station_id", "pickup", "drop", "edge_ids"} or stop.get("station_id") not in stations:
                return fail(f"{tid}: invalid stop {stop}")
            pickup, drop = stop.get("pickup", 0), stop.get("drop", 0)
            if type(pickup) is not int or type(drop) is not int or pickup < 0 or drop < 0:
                return fail(f"{tid}: pickup/drop must be integers >= 0")
            goal = legs.node_of[stop["station_id"]]
            if "edge_ids" in stop:
                path = stop["edge_ids"]
            else:
                leg = legs.leg(node, goal, now)
                if leg is None:
                    unserved = True
                    break
                path = list(leg.edge_ids)
            for edge_id in path:
                edge = legs.edges.get(edge_id)
                if edge is None or edge["from"] != node or edge_id in legs.closed_at(now):
                    return fail(f"{tid}: invalid or closed edge {edge_id} at minute {now:g}")
                now += legs.minutes(edge_id)
                if now > legs.deadline + EPS:
                    return fail(f"{tid}: deadline exceeded")
                km += edge["distance_km"]
                node = edge["to"]
            if node != goal:
                return fail(f"{tid}: path does not reach {stop['station_id']}")
            if drop > load:
                return fail(f"{tid}: drop exceeds load at {stop['station_id']}")
            load = load - drop + pickup
            if load > trucks[tid]["capacity"]:
                return fail(f"{tid}: capacity exceeded")
            timelines.append((now, tid, index, stop["station_id"], pickup, drop))
        timelines.append(("end", tid, km, now, load))

    # global replay in time order for station stock
    stock = {sid: s["available"] for sid, s in stations.items()}
    visits = sorted((t for t in timelines if t[0] != "end"), key=lambda t: (t[0], t[1], t[2]))
    for _, tid, _, sid, pickup, drop in visits:
        if pickup > stock[sid] + drop:
            return fail(f"{tid}: insufficient stock at {sid}")
        stock[sid] += drop - pickup
    ends = [t for t in timelines if t[0] == "end"]
    unmet = sum(max(0, s["target"] - stock[sid]) for sid, s in stations.items())
    metrics = {
        "distance_km": sum(e[2] for e in ends),
        "makespan_minutes": max((e[3] for e in ends), default=0.0),
        "unmet_target": unmet,
        "final_stock": stock,
    }
    complete = unmet == 0 and not unserved and all(e[4] == 0 for e in ends)
    if not complete:
        errors.append("incomplete: unmet target, unserved stop or van not empty")
    return ValidationResult(True, complete, errors, metrics)
