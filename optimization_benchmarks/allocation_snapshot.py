
from dataclasses import dataclass, field
import math
import random


@dataclass
class Van:
    id: int
    pos: object
    load: int = 0
    time: float = 0.0
    route: list = field(default_factory=list)  # [{"station", "delta"}]


@dataclass
class Solution:
    plan: dict            # van_id -> list of stops
    vans: list            # list[Van]
    leftover: dict        # station -> unresolved imbalance (empty if solved)

    @property
    def makespan(self):   # metric 1: max time among vans
        return max((v.time for v in self.vans), default=0.0)

    @property
    def total_time(self): # sum of van times (proxy for total distance)
        return sum(v.time for v in self.vans)


def allocate(current, target, van_starts, cap, dist):
    stations = set(current) | set(target)
    # delta > 0: surplus (pick up), delta < 0: deficit (drop off)
    delta = {s: current.get(s, 0) - target.get(s, 0) for s in stations}
    vans = [Van(i, s) for i, s in enumerate(van_starts)]

    def moves(v):
        """Feasible next moves of van v as (station, kind, qty)."""
        res = []
        if v.load < cap:
            for s, d in delta.items():
                if d > 0:
                    res.append((s, "pickup", min(cap - v.load, d)))
        if v.load > 0:
            for s, d in delta.items():
                if d < 0:
                    res.append((s, "drop", min(v.load, -d)))
        return res

    while True:
        # vans that still have something useful to do
        options = []
        for v in vans:
            m = moves(v)
            if m:
                best = min(m, key=lambda x: dist(v.pos, x[0]))
                options.append((v, best))
        if not options:
            break
        # the van with the smallest current time acts next (balances workload)
        v, (s, kind, qty) = min(options, key=lambda o: o[0].time)

        v.time += dist(v.pos, s)
        v.pos = s
        if kind == "pickup":
            v.load += qty
            delta[s] -= qty
            v.route.append({"station": s, "delta": +qty})
        else:
            v.load -= qty
            delta[s] += qty
            v.route.append({"station": s, "delta": -qty})

    leftover = {s: d for s, d in delta.items() if d != 0}
    # scooters still on vans count as unresolved too
    for v in vans:
        if v.load:
            leftover[f"van{v.id}_load"] = v.load
    plan = {v.id: v.route for v in vans}
    return Solution(plan, vans, leftover)


def validate(sol, current, target, van_starts, cap):
    """Raises AssertionError if the solution is infeasible."""
    stock = dict(current)
    for s in target:
        stock.setdefault(s, 0)
    for vid, route in sol.plan.items():
        load = 0
        for stop in route:
            s, d = stop["station"], stop["delta"]
            load += d
            stock[s] -= d
            assert 0 <= load <= cap, f"van {vid}: load {load} out of [0,{cap}]"
            assert stock[s] >= 0, f"station {s}: negative stock"
    if not sol.leftover:
        for s, t in target.items():
            assert stock[s] == t, f"station {s}: {stock[s]} != target {t}"
        assert all(v.load == 0 for v in sol.vans), "vans must end empty"
    return True


def print_plan(sol):
    for v in sol.vans:
        print(f"Van {v.id}: time={v.time:.1f}, stops={len(v.route)}")
        for st in v.route:
            sign = "+" if st["delta"] > 0 else ""
            print(f"   {st['station']}: {sign}{st['delta']}")
    print("makespan:", round(sol.makespan, 1),
          "| total:", round(sol.total_time, 1))
    if sol.leftover:
        print("UNRESOLVED:", sol.leftover)


# ----------------------- self-test with a dummy map -----------------------
def _make_instance(n_stations=20, n_scooters=180, n_vans=3, seed=1):
    rnd = random.Random(seed)
    coords = {f"S{i}": (rnd.random() * 10, rnd.random() * 10)
              for i in range(n_stations)}
    names = list(coords)
    # random target distribution
    target = {s: 0 for s in names}
    for _ in range(n_scooters):
        target[rnd.choice(names)] += 1
    # current = target after random shuffling of ~40% of scooters
    current = dict(target)
    for _ in range(int(n_scooters * 0.4)):
        a = rnd.choice([s for s in names if current[s] > 0])
        b = rnd.choice(names)
        current[a] -= 1
        current[b] += 1
    starts = [rnd.choice(names) for _ in range(n_vans)]

    def dist(a, b):  # temporary: Euclidean distance as "travel time"
        (x1, y1), (x2, y2) = coords[a], coords[b]
        return math.hypot(x1 - x2, y1 - y2)

    return current, target, starts, dist


if __name__ == "__main__":
    for seed in range(50):
        n_v = 2 + seed % 4
        cur, tgt, starts, dist = _make_instance(
            n_stations=15 + seed % 10, n_scooters=150 + seed % 51,
            n_vans=n_v, seed=seed)
        sol = allocate(cur, tgt, starts, 10, dist)
        validate(sol, cur, tgt, starts, 10)
        assert not sol.leftover
    print("50 random tests passed.\n")

    cur, tgt, starts, dist = _make_instance()
    sol = allocate(cur, tgt, starts, 10, dist)
    print_plan(sol)
