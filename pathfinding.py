"""Pathfinding on the weighted directed road graph of a benchmarks_v2 case.

Public API (see UML):
    find_path(case, start, goal, closed_edges=(), cost_mode="time") -> PathResult | None

Conventions (agreed contract, keep stable for allocation/optimization/simulation):
    * start / goal are NODE ids (a station's node is stations[i]["node_id"]).
    * closed_edges is any iterable of edge ids; those edges are skipped.
    * cost_mode: "time"     -> minimize minutes, ties broken by km
                 "distance" -> minimize km, ties broken by minutes
    * Travel minutes come from edge["travel_minutes"][case["period"]].
    * start == goal -> PathResult((), 0.0, 0.0).
    * No path -> None (never an exception). Unknown node / bad cost_mode -> ValueError.
    * With cost_mode="time" the result is identical to benchmark.RoadGraph.path.
"""

from collections import defaultdict
from typing import NamedTuple
from heapq import heappop, heappush
from math import inf

COST_MODES = ("time", "distance")


class PathResult(NamedTuple):
    edge_ids: tuple
    distance_km: float
    travel_minutes: float


class PathFinder:
    """Graph built once per case; reuse it for many queries."""

    def __init__(self, case):
        self.period = case["period"]
        self.nodes = {node["id"] for node in case["nodes"]}
        self.edges = {edge["id"]: edge for edge in case["edges"]}
        self.outgoing = defaultdict(list)
        for edge in case["edges"]:
            self.outgoing[edge["from"]].append(edge)
        self._cache = {}

    def _minutes(self, edge):
        return edge["travel_minutes"][self.period]

    def find(self, start, goal, closed_edges=(), cost_mode="time"):
        if cost_mode not in COST_MODES:
            raise ValueError(
                f"cost_mode must be one of {COST_MODES}, got {cost_mode!r}"
            )
        if start not in self.nodes or goal not in self.nodes:
            raise ValueError(
                f"Unknown node: {start if start not in self.nodes else goal}"
            )
        closed = frozenset(closed_edges)
        key = (start, goal, closed, cost_mode)
        if key not in self._cache:
            self._cache[key] = self._dijkstra(start, goal, closed, cost_mode == "time")
        return self._cache[key]

    def _dijkstra(self, source, target, closed, by_time):
        # Cost is a pair (primary, secondary); sums are accumulated in the same
        # order as in the evaluator so floats match exactly.
        queue = [(0.0, 0.0, source)]
        best = {source: (0.0, 0.0)}
        parent = {}
        while queue:
            first, second, node = heappop(queue)
            if (first, second) != best[node]:
                continue
            if node == target:
                route = []
                while node != source:
                    edge = parent[node]
                    route.append(edge["id"])
                    node = edge["from"]
                route.reverse()
                minutes, km = (first, second) if by_time else (second, first)
                return PathResult(tuple(route), km, minutes)
            for edge in self.outgoing[node]:
                if edge["id"] in closed:
                    continue
                m, d = self._minutes(edge), edge["distance_km"]
                cost = (first + m, second + d) if by_time else (first + d, second + m)
                following = edge["to"]
                if cost < best.get(following, (inf, inf)):
                    best[following] = cost
                    parent[following] = edge
                    heappush(queue, (*cost, following))
        return None


_finders = {}


def find_path(case, start, goal, closed_edges=(), cost_mode="time"):
    """Functional wrapper with a per-case PathFinder cache."""
    entry = _finders.get(id(case))
    if entry is None or entry[0] is not case or entry[1].period != case["period"]:
        if len(_finders) > 64:
            _finders.clear()
        entry = _finders[id(case)] = (case, PathFinder(case))
    return entry[1].find(start, goal, closed_edges, cost_mode)
