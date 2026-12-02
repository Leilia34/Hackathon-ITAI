"""Local search for scooter rebalancing routes."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from heapq import merge
from itertools import combinations
from math import fsum, inf, isfinite


MAX_PLANNED_MAKESPAN_GROWTH = 0.05


@dataclass(frozen=True)
class RouteMetrics:
    makespan: float
    total_distance: float
    total_time: float

    @property
    def objective(self):
        return self.total_distance, self.makespan

    def improves(self, other):
        # Equivalent sums can differ by roundoff when stops move between vans.
        tolerance = 1e-9
        if abs(self.total_distance - other.total_distance) > tolerance:
            return self.total_distance < other.total_distance
        return self.makespan < other.makespan - tolerance


@dataclass(frozen=True)
class _RouteEvaluation:
    time: float
    distance: float
    events: list


def _evaluate_route(route, start, cap, leg_cost, van_order, deadline=inf):
    position = start
    load = 0
    elapsed = 0.0
    distances = []
    events = []
    for stop_order, stop in enumerate(route):
        station, delta = stop["station"], stop["delta"]
        if not isinstance(delta, int) or isinstance(delta, bool):
            return None
        drop = stop.get("drop", max(0, -delta))
        if drop > load:
            return None
        load += delta
        if not 0 <= load <= cap:
            return None

        cost = leg_cost(position, station, elapsed)
        if cost is None:
            return None
        travel_time, leg_distance = cost
        if not isfinite(travel_time) or not isfinite(leg_distance):
            return None
        if travel_time < 0 or leg_distance < 0:
            raise ValueError("Leg costs must be nonnegative")
        elapsed += travel_time
        distances.append(leg_distance)
        if not isfinite(elapsed) or elapsed > deadline:
            return None
        events.append((elapsed, van_order, stop_order, station, delta))
        position = station

    if load != 0:
        return None
    return _RouteEvaluation(elapsed, fsum(distances), events)


def _fleet_metrics(evaluations, current, target):
    if any(evaluation is None for evaluation in evaluations.values()):
        return None
    distance = fsum(evaluation.distance for evaluation in evaluations.values())
    total_time = sum(evaluation.time for evaluation in evaluations.values())
    makespan = max((evaluation.time for evaluation in evaluations.values()), default=0.0)
    if not isfinite(distance) or not isfinite(total_time):
        return None

    stocks = current.copy()
    # Van order and stop order break simultaneous-arrival ties consistently.
    for _, _, _, station, delta in merge(*(item.events for item in evaluations.values())):
        if station not in stocks or stocks[station] < delta:
            return None
        stocks[station] -= delta
    if stocks != target:
        return None
    return RouteMetrics(makespan, distance, total_time)


def _normalize_stocks(current, target):
    stations = current.keys() | target.keys()
    current = {station: current.get(station, 0) for station in stations}
    target = {station: target.get(station, 0) for station in stations}
    if any(stock < 0 for stock in current.values()) or any(stock < 0 for stock in target.values()):
        raise ValueError("Station stocks must be nonnegative")
    return current, target


def evaluate_solution(sol, current, target, van_starts, cap, leg_cost):
    """Return metrics for feasible routes, or None for infeasible routes.

    leg_cost(origin, destination, departure) returns (travel_time, distance)
    along one path, or None for an unreachable destination. Stops take no
    service time. Routes finish at their last stop and do not return to a depot.
    """
    if cap < 0:
        raise ValueError("Capacity must be nonnegative")
    if sol.leftover or set(sol.plan) - set(range(len(van_starts))):
        return None
    current, target = _normalize_stocks(current, target)
    evaluations = {
        van: _evaluate_route(sol.plan.get(van, ()), start, cap, leg_cost, van)
        for van, start in enumerate(van_starts)
    }
    return _fleet_metrics(evaluations, current, target)


def _intra_route_moves(routes):
    for van, route in routes.items():
        for start in range(len(route)):
            for end in range(start + 2, len(route) + 1):
                yield {van: route[:start] + route[start:end][::-1] + route[end:]}

            without_stop = route[:start] + route[start + 1:]
            for gap in range(len(route)):
                if gap != start:
                    yield {van: without_stop[:gap] + route[start:start + 1] + without_stop[gap:]}


def _transfer_moves(routes):
    for first, second in combinations(routes, 2):
        if routes[first] or routes[second]:
            yield {first: routes[second], second: routes[first]}

    for source, route in routes.items():
        # Equal prefix loads bound a segment with zero net load change.
        starts_by_load = defaultdict(list)
        starts_by_load[0].append(0)
        load = 0
        for end, stop in enumerate(route, 1):
            load += stop["delta"]
            for start in starts_by_load[load]:
                segment = route[start:end]
                remainder = route[:start] + route[end:]
                for destination, destination_route in routes.items():
                    if destination == source:
                        continue
                    for gap in range(len(destination_route) + 1):
                        yield {
                            source: remainder,
                            destination: destination_route[:gap] + segment + destination_route[gap:],
                        }
            starts_by_load[load].append(end)


def _build_solution(routes, starts, evaluations):
    from allocation import Solution, Van

    vans = []
    for van, start in starts.items():
        route = routes[van]
        position = route[-1]["station"] if route else start
        vans.append(Van(van, position, time=evaluations[van].time, route=route))
    return Solution(routes, vans, {})


def optimize_allocation(
    sol, current, target, van_starts, cap, leg_cost, *,
    max_candidates=5_000, time_dependent=False,
):
    """Return the best feasible Solution, or sol itself without improvement.

    See evaluate_solution for the leg_cost callback and route timing model.
    Pass the same travel-time model to allocate so its stored times agree
    with the initial metrics. Evaluate both solutions to report distance.

    The graph and traffic model must be stable for this call. Set time_dependent
    when leg_cost depends on departure time. The cache is discarded after this
    call, so a later call observes changed road or traffic conditions.
    """
    from allocation import validate

    starts = dict(enumerate(van_starts))
    if cap < 0 or sol.plan.keys() - starts.keys():
        raise ValueError("Invalid capacity or missing van start")
    if sol.leftover:
        raise ValueError("The initial allocation has unresolved imbalances")

    current, target = _normalize_stocks(current, target)
    try:
        validate(sol, current, target, van_starts, cap)
    except AssertionError as error:
        raise ValueError("The initial allocation failed allocation.validate") from error

    def accepted(routes, evaluations):
        candidate = _build_solution(routes, starts, evaluations)
        try:
            return validate(candidate, current, target, van_starts, cap)
        except AssertionError:
            return False

    routes = {van: list(sol.plan.get(van, ())) for van in starts}
    improved, evaluations = _search(
        routes, starts, current, target, cap, leg_cost, max_candidates,
        time_dependent=time_dependent, accepted=accepted,
    )
    return _build_solution(deepcopy(improved), starts, evaluations) if improved is not None else sol


def optimize(case, solution, *, path=None, max_candidates=5_000):
    """Improve a benchmarks_v2 stop plan for the planning snapshot.

    Minimize distance with up to 5% growth over the initial planning
    makespan, subject to the case deadline. The limit is fixed throughout
    the search and applies before any future road closures occur.

    path(origin_node, destination_node) returns (edge_ids, minutes, km)
    on one path, or None. The default uses the benchmark RoadGraph. The
    simulation step supplies explicit paths after optimization.
    """
    from benchmarks_v2.benchmark import EPS, RoadGraph, parse_routes, validate_case

    planning_case = {**case, "events": []}
    validate_case(planning_case)
    trucks = {truck["id"]: truck for truck in case["trucks"]}
    stations = {station["id"]: station for station in case["stations"]}
    plans = parse_routes(solution, trucks, stations)
    starts = {truck_id: (None, trucks[truck_id]["start_node_id"]) for truck_id in sorted(trucks)}
    station_keys = {sid: (sid, station["node_id"]) for sid, station in stations.items()}
    current = {station_keys[sid]: station["available"] for sid, station in stations.items()}
    target = {station_keys[sid]: station["target"] for sid, station in stations.items()}
    get_path = RoadGraph(planning_case).path if path is None else path

    def leg_cost(origin, destination, departure):
        result = get_path(origin[1], destination[1])
        return None if result is None else (result[1], result[2])

    routes = {
        truck: [
            {
                "station": station_keys[stop["station_id"]],
                "delta": stop.get("pickup", 0) - stop.get("drop", 0),
                "drop": stop.get("drop", 0),
            }
            for stop in plans.get(truck, ())
        ]
        for truck in starts
    }
    improved, _ = _search(
        routes, starts, current, target, 10, leg_cost, max_candidates,
        deadline=case["deadline_minutes"] + EPS,
        makespan_growth=MAX_PLANNED_MAKESPAN_GROWTH, time_tolerance=EPS,
    )
    if improved is None:
        return solution

    return {
        "routes": [
            {
                "truck_id": truck,
                "stops": [
                    {
                        "station_id": stop["station"][0],
                        "pickup": stop["delta"] + stop["drop"],
                        "drop": stop["drop"],
                    }
                    for stop in route
                ],
            }
            for truck, route in improved.items()
        ]
    }


def _search(
    best_routes, starts, current, target, cap, leg_cost, max_candidates, *,
    deadline=inf, time_dependent=False, accepted=None,
    makespan_growth=None, time_tolerance=0.0,
):
    if max_candidates < 0:
        raise ValueError("Candidate budget must be nonnegative")

    @lru_cache(maxsize=32_768)
    def cached_leg(origin, destination, departure):
        return leg_cost(origin, destination, departure)

    def cost_at(origin, destination, departure):
        return cached_leg(origin, destination, departure if time_dependent else 0.0)

    evaluations = {
        van: _evaluate_route(route, starts[van], cap, cost_at, van, deadline)
        for van, route in best_routes.items()
    }
    best_metrics = _fleet_metrics(evaluations, current, target)
    if best_metrics is None:
        raise ValueError("The initial allocation is infeasible on this graph")
    if makespan_growth is not None:
        planning_limit = best_metrics.makespan * (1 + makespan_growth)
        deadline = min(deadline, planning_limit + time_tolerance)

    remaining = max_candidates
    changed = False
    while remaining:
        next_metrics = best_metrics
        next_routes = next_evaluations = None

        intra = _intra_route_moves(best_routes)
        transfers = _transfer_moves(best_routes)
        # Interleave move types so a large intra-route search cannot starve transfers.
        while remaining:
            intra_move = next(intra, None)
            transfer = next(transfers, None)
            if intra_move is None and transfer is None:
                break
            for move in (intra_move, transfer):
                if move is None or remaining == 0:
                    continue
                remaining -= 1
                candidate = evaluations.copy()
                for van, route in move.items():
                    candidate[van] = _evaluate_route(route, starts[van], cap, cost_at, van, deadline)
                metrics = _fleet_metrics(candidate, current, target)
                if metrics is None or not metrics.improves(next_metrics):
                    continue
                if accepted is not None and not accepted({**best_routes, **move}, candidate):
                    continue
                next_routes, next_evaluations, next_metrics = move, candidate, metrics

        if next_routes is None:
            break
        best_routes.update(next_routes)
        evaluations, best_metrics = next_evaluations, next_metrics
        changed = True

    return (best_routes if changed else None), evaluations
