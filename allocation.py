"""
allocation.py - initial greedy, capacity-aware allocation plan.

Public API:
    allocate(case) -> {"routes": [...]}
    validate(case, solution) -> ValidationResult

The allocator creates station stops only. It does not plan around future road
closures and does not include edge_ids; simulation is responsible for routing
details and dynamic replanning.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from pathfinding import find_path

EPS = 1e-9


class _Legs:
    """Small adapter around Liubov's shared pathfinding implementation."""

    def __init__(self, case):
        self.case = case
        self.deadline = case["deadline_minutes"]
        self.period = case["period"]
        self.edges = {edge["id"]: edge for edge in case["edges"]}
        self.node_of = {station["id"]: station["node_id"] for station in case["stations"]}
        self._cache = {}

    def leg(self, start, goal):
        """Return the fastest static path, or None if no path exists."""
        key = (start, goal)
        if key not in self._cache:
            self._cache[key] = find_path(
                self.case, start, goal, closed_edges=(), cost_mode="time"
            )
        return self._cache[key]


def allocate(case):
    """Build an initial greedy plan containing station stops only."""
    legs = _Legs(case)
    deadline = legs.deadline
    stations = sorted(station["id"] for station in case["stations"])
    balance = {
        station["id"]: station["available"] - station["target"]
        for station in case["stations"]
    }

    vans = [
        {
            "id": truck["id"],
            "node": truck["start_node_id"],
            "load": truck["initial_load"],
            "cap": truck["capacity"],
            "time": 0.0,
            "stops": [],
        }
        for truck in sorted(case["trucks"], key=lambda truck: truck["id"])
    ]

    def reachable_deficit(node, minute):
        """Check whether a loaded van can reach a deficit before the deadline."""
        for station_id in stations:
            if balance[station_id] < 0:
                leg = legs.leg(node, legs.node_of[station_id])
                if leg is not None and minute + leg.travel_minutes <= deadline + EPS:
                    return True
        return False

    def best_move(van):
        best = None

        for station_id in stations:
            delta = balance[station_id]

            if delta > 0 and van["load"] < van["cap"]:
                kind = "pickup"
                quantity = min(van["cap"] - van["load"], delta)
            elif delta < 0 and van["load"] > 0:
                kind = "drop"
                quantity = min(van["load"], -delta)
            else:
                continue

            leg = legs.leg(van["node"], legs.node_of[station_id])
            if leg is None:
                continue

            arrival = van["time"] + leg.travel_minutes
            if arrival > deadline + EPS:
                continue

            if kind == "pickup" and not reachable_deficit(
                legs.node_of[station_id], arrival
            ):
                continue

            key = (leg.travel_minutes, leg.distance_km, station_id)
            if best is None or key < best[0]:
                best = (key, station_id, kind, quantity, leg, arrival)

        return best

    while True:
        options = []

        for van in vans:
            move = best_move(van)
            if move is not None:
                options.append((van["time"], van["id"], van, move))

        if not options:
            break

        _, _, van, (_, station_id, kind, quantity, leg, arrival) = min(
            options, key=lambda option: (option[0], option[1])
        )

        # edge_ids are deliberately omitted; simulation generates them later.
        van["stops"].append({"station_id": station_id, kind: quantity})
        van["time"] = arrival
        van["node"] = legs.node_of[station_id]

        if kind == "pickup":
            van["load"] += quantity
            balance[station_id] -= quantity
        else:
            van["load"] -= quantity
            balance[station_id] += quantity

    return {
        "routes": [
            {"truck_id": van["id"], "stops": van["stops"]}
            for van in vans
            if van["stops"]
        ]
    }


@dataclass
class ValidationResult:
    feasible: bool
    complete: bool
    errors: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    @property
    def ok(self):
        return self.feasible and self.complete


def validate(case, solution):
    """
    Independently replay a station-stop plan using the shared pathfinder.

    This validation is static: future road-closure events and edge_ids are not
    part of the allocation plan. Dynamic routing belongs to simulation.
    """
    legs = _Legs(case)
    stations = {station["id"]: station for station in case["stations"]}
    trucks = {truck["id"]: truck for truck in case["trucks"]}
    errors = []

    def fail(message):
        errors.append(message)
        return ValidationResult(False, False, errors, {})

    if not isinstance(solution, dict) or set(solution) != {"routes"}:
        return fail("solution must contain only 'routes'")
    if not isinstance(solution["routes"], list):
        return fail("'routes' must be a list")

    seen_trucks = set()
    timelines = []
    unserved = False

    for route in solution["routes"]:
        if not isinstance(route, dict) or set(route) != {"truck_id", "stops"}:
            return fail("route must contain only truck_id and stops")
        if not isinstance(route["stops"], list):
            return fail("route stops must be a list")

        truck_id = route["truck_id"]
        if truck_id not in trucks or truck_id in seen_trucks:
            return fail(f"unknown or repeated truck {truck_id}")
        seen_trucks.add(truck_id)

        truck = trucks[truck_id]
        node = truck["start_node_id"]
        now = 0.0
        load = truck["initial_load"]
        distance_km = 0.0

        for index, stop in enumerate(route["stops"]):
            if not isinstance(stop, dict):
                return fail(f"{truck_id}: stop must be a dictionary")
            if set(stop) - {"station_id", "pickup", "drop"}:
                return fail(f"{truck_id}: invalid stop fields {stop}")
            station_id = stop.get("station_id")
            if station_id not in stations:
                return fail(f"{truck_id}: unknown station {station_id}")

            pickup = stop.get("pickup", 0)
            drop = stop.get("drop", 0)
            if (
                type(pickup) is not int
                or type(drop) is not int
                or pickup < 0
                or drop < 0
                or (pickup == 0 and drop == 0)
            ):
                return fail(f"{truck_id}: pickup/drop must be non-negative integers")

            goal = legs.node_of[station_id]
            leg = legs.leg(node, goal)
            if leg is None:
                unserved = True
                break

            now += leg.travel_minutes
            if now > legs.deadline + EPS:
                return fail(f"{truck_id}: deadline exceeded")

            distance_km += leg.distance_km
            node = goal

            if drop > load:
                return fail(f"{truck_id}: drop exceeds load at {station_id}")

            load = load - drop + pickup
            if load > truck["capacity"]:
                return fail(f"{truck_id}: capacity exceeded")

            timelines.append(
                (now, truck_id, index, station_id, pickup, drop)
            )

        timelines.append(("end", truck_id, distance_km, now, load))

    # Replay station stock in chronological order.
    stock = {
        station_id: station["available"]
        for station_id, station in stations.items()
    }
    visits = sorted(
        (item for item in timelines if item[0] != "end"),
        key=lambda item: (item[0], item[1], item[2]),
    )

    for _, truck_id, _, station_id, pickup, drop in visits:
        if pickup > stock[station_id] + drop:
            return fail(f"{truck_id}: insufficient stock at {station_id}")
        stock[station_id] += drop - pickup

    ends = [item for item in timelines if item[0] == "end"]
    unmet = sum(
        max(0, station["target"] - stock[station_id])
        for station_id, station in stations.items()
    )

    metrics = {
        "distance_km": sum(item[2] for item in ends),
        "makespan_minutes": max((item[3] for item in ends), default=0.0),
        "unmet_target": unmet,
        "final_stock": stock,
    }

    complete = (
        unmet == 0
        and not unserved
        and all(item[4] == 0 for item in ends)
    )
    if not complete:
        errors.append("incomplete: unmet target, unserved stop or van not empty")

    return ValidationResult(True, complete, errors, metrics)
