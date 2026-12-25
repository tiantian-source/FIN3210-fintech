"""FXShield V1.0 specification: single-maturity teaching verification, no I/O."""

from collections import Counter
from math import ceil, exp, fsum, isfinite, sqrt
from statistics import mean, median, stdev
from engine import pricing as _gk, scenarios

VERSION = "cqo-v1.0.cto.1"
TOL = 1e-7  # CNY absolute for economic comparisons; USD absolute for notional


def number(x, name, minimum=None, maximum=None):
    if isinstance(x, bool) or x in (None, ""):
        raise ValueError(name)
    v = float(x)
    if (
        not isfinite(v)
        or (minimum is not None and v < minimum)
        or (maximum is not None and v > maximum)
    ):
        raise ValueError(name)
    return v


def prices(s, k, rd, rf, t, vol, notional=None):
    for x, name in ((s, "spot"), (k, "strike")):
        if number(x, name) <= 0:
            raise ValueError(name)
    p = _gk(s, k, rd, rf, t, vol)
    return dict(
        **p,
        points=p["forward"] - s,
        put_total=None if notional is None else p["put"] * number(notional, "notional", 0),
        unit="CNY/USD",
        source="synthetic",
        T=t,
        spot=s,
        strike=k,
        notional=notional,
        version=VERSION
    )


def simulate(s, sigma, t, seed=3210, n=10000):
    return scenarios(s, 0, sigma, t, n, seed)


def exposure(rows):
    dates = {}
    seen = set()
    for row in rows:
        if row["id"] in seen:
            raise ValueError("duplicate flow")
        seen.add(row["id"])
        if row["cancelled"]:
            continue
        amount = number(row["amount_usd"], "amount", 0)
        left = amount - number(row["settled_usd"], "settled", 0, amount)
        d = dates.setdefault(
            row["due_date"], dict(receivable=0, payable=0, forecast=0, restricted=0)
        )
        kind = row["direction"]
        if kind not in ("receivable", "payable"):
            raise ValueError("direction")
        if kind == "receivable" and row.get("availability", "confirmed") != "confirmed":
            d[row["availability"]] += left
        else:
            d[kind] += left
    for d in dates.values():
        d.update(
            net=d["receivable"] - d["payable"],
            natural_ratio=(
                min(d["receivable"], d["payable"]) / d["receivable"] if d["receivable"] else None
            ),
        )
    return dates


def pnl(s, E, C, xf, xp, F, K, p, G=0, existing=0):
    return E * s - C + existing + xf * (F - s) + xp * max(K - s, 0) - xp * p - G


def contribution(s, positions):
    return sum(
        r["remaining_notional"]
        * (
            (r["contracted_forward_rate"] - s)
            if r["instrument"] == "forward"
            else max(r["strike"] - s, 0) - r["premium_unit"]
        )
        for r in positions
    )


def quantile(ordered, q):
    return ordered[max(0, ceil(q * len(ordered)) - 1)]


def histogram(xs, bins=30):
    lo, hi = min(xs), max(xs)
    if lo == hi:
        return [[lo, hi, len(xs)]]
    width = (hi - lo) / bins
    counts = [0] * bins
    for x in xs:
        counts[min(bins - 1, int((x - lo) / width))] += 1
    return [[lo + i * width, lo + (i + 1) * width, c] for i, c in enumerate(counts)]


def risk(profits, target):
    a = sorted(profits)
    n = len(a)
    if not n:
        raise ValueError("empty sample")
    k, rem = divmod(n, 20)
    short = lambda i: max(target - a[i], 0)
    tail = (fsum(short(i) for i in range(k)) + (rem / 20) * short(k)) / (n / 20)
    return dict(
        mean=mean(a),
        median=median(a),
        p05=quantile(a, 0.05),
        p95=quantile(a, 0.95),
        loss_rate=sum(x < 0 for x in a) / n,
        miss_rate=sum(x < target for x in a) / n,
        var95=short(n - ceil(0.95 * n)),
        cvar95=tail,
    )


def fits(candidate, current):
    if current is None:
        return True
    for key in ("cvar95", "premium", "notional"):
        delta = candidate[key] - current[key]
        if abs(delta) > TOL:
            return delta < 0
    return False


def optimize(
    samples,
    E,
    C,
    F,
    K,
    p,
    target,
    rho,
    budget,
    positions=(),
    *,
    unlimited=False,
    stress=(),
    floor=None,
    grid=20,
    liquidity=False,
    fee=0
):
    if E <= 0:
        return dict(status="UNSUPPORTED_NET_PAYABLE" if E < 0 else "NO_NET_RECEIVABLE")
    if liquidity:
        return dict(status="MISSING_LIQUIDITY_RULES")
    if budget is None and not unlimited:
        return dict(status="MISSING_PREMIUM_BUDGET")
    if floor is not None and not stress:
        return dict(status="MISSING_STRESS_SCENARIOS")
    number(rho, "coverage", 0, 1)
    number(p, "premium", 0)
    if budget is not None:
        number(budget, "budget", 0)
    if any(
        r.get("instrument") not in ("forward", "put")
        or r.get("direction")
        not in (None, "sell_USD" if r.get("instrument") == "forward" else "long_USD_put")
        or not isfinite(r["remaining_notional"])
        or r["remaining_notional"] < 0
        for r in positions
    ):
        return dict(status="UNSUPPORTED_PAYOFF")
    if not samples or any(not isfinite(x) or x <= 0 for x in samples):
        raise ValueError("invalid FX scenarios")
    existing = sum(r["remaining_notional"] for r in positions)
    limit = rho * E - existing
    if limit < -TOL:
        return dict(status="EXCESS_EXISTING", excess=-limit)
    limit = max(0, limit)
    ordered = sorted(samples)
    n = len(ordered)
    # All supported positions are long puts or short USD forwards. Total hedged <= E:
    # scenario profit is nondecreasing in S, so the lowest spot tail is exact.
    base = lambda s: E * s - C + contribution(s, positions) - fee
    base_values = [base(s) for s in ordered]

    def values(xf, xp, spots, bases):
        return [b + xf * (F - s) + xp * (max(K - s, 0) - p) for s, b in zip(spots, bases)]

    tailn = ceil(n / 20)
    spots = ordered[:tailn]
    bases = base_values[:tailn]
    stress_base = [base(s) for s in stress]
    best = {k: None for k in ["optimal", "forward_only", "put_only"]}
    reasons = Counter()
    total = valid = 0

    def snapshot(xf, xp):
        a = values(xf, xp, ordered, base_values)
        z = risk(a, target)
        return dict(
            **z,
            xf=xf,
            xp=xp,
            premium=xp * p,
            notional=xf + xp,
            coverage=(existing + xf + xp) / E,
            coverage_slack=limit - xf - xp,
            budget_slack=None if budget is None else budget - xp * p,
            stress_slack=(
                min(values(xf, xp, stress, stress_base)) - floor if floor is not None else None
            ),
            histogram=histogram(a),
            curve=[
                [s, pnl(s, E, C, xf, xp, F, K, p, fee, contribution(s, positions))] for s in stress
            ]
        )

    for i in range(grid + 1 if limit else 1):
        for j in range(grid - i + 1 if limit else 1):
            xf, xp = i * limit / grid, j * limit / grid
            total += 1
            if budget is not None and xp * p > budget + TOL:
                reasons["PREMIUM_BUDGET"] += 1
                continue
            if floor is not None and min(values(xf, xp, stress, stress_base)) < floor - TOL:
                reasons["STRESS_FLOOR"] += 1
                continue
            valid += 1
            d = [max(target - z, 0) for z in values(xf, xp, spots, bases)]
            k, rem = divmod(n, 20)
            score = (fsum(d[:k]) + (rem / 20 * d[-1] if rem else 0)) / (n / 20)
            cand = dict(cvar95=score, premium=xp * p, notional=xf + xp, xf=xf, xp=xp)
            for key in (
                ["optimal"]
                + (["forward_only"] if i and not j else [])
                + (["put_only"] if j and not i else [])
            ):
                if fits(cand, best[key]):
                    best[key] = cand
    return dict(
        status="SUCCESS" if valid else "INFEASIBLE",
        baseline=snapshot(0, 0),
        grid=grid,
        tolerance=TOL,
        qmax=limit,
        candidates=total,
        feasible=valid,
        reasons=dict(reasons),
        **{k: snapshot(v["xf"], v["xp"]) if v else None for k, v in best.items()}
    )


def delivery(available, occupied, operating, position, ratio=None):
    if position["settlement_type"] == "cash":
        return dict(status="CASH_SETTLEMENT_PENDING", gap=None)
    if available is None or occupied is None:
        return dict(status="MISSING_DATA", gap=None)
    A = available + operating - occupied
    conditional = position["instrument"] == "put" and position.get("exercise_status") != "confirmed"
    ratio = (
        (position.get("exercise_ratio") if ratio is None else ratio)
        if position["instrument"] == "put"
        else 1
    )
    if ratio is None:
        return dict(status="MISSING_DATA", gap=None)
    demand = number(ratio, "exercise_ratio", 0, 1) * position["remaining_notional"]
    gap = max(demand - max(A, 0), 0)
    return dict(
        status=("CONDITIONAL_GAP" if conditional else "CONFIRMED_GAP") if gap else "NO_GAP",
        gap=gap,
        available=A,
        operating_shortage=max(-A, 0),
        demand=demand,
        certainty="conditional" if conditional else "confirmed",
    )
