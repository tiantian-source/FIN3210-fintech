"""Teaching reference engine: USD/CNY, CNY per USD, ACT/365, annual continuous rates.
Synthetic scenarios only. Enumerates a finite notional grid; not a global continuous solver.
"""

from math import exp, log, sqrt, erf, ceil, isfinite
from random import Random
from datetime import date
import hashlib, json

VERSION = "4.0.0-demo"


def positive(x, name, zero=False):
    if not isfinite(x) or x < 0 or (not zero and x == 0):
        raise ValueError(name + " invalid")


def pricing(s, k, rd, rf, t, vol):
    for x, n, z in [
        (s, "spot", False),
        (k, "strike", False),
        (t, "tenor", True),
        (vol, "vol", True),
    ]:
        positive(x, n, z)
    if not all(isfinite(x) for x in [rd, rf]) or max(abs(rd), abs(rf)) > 1:
        raise ValueError("rate invalid")
    f = s * exp((rd - rf) * t)
    nd = lambda x: (1 + erf(x / sqrt(2))) / 2
    if t == 0:
        return dict(forward=s, put=max(k - s, 0), call=max(s - k, 0))
    if vol == 0:
        return dict(forward=f, put=exp(-rd * t) * max(k - f, 0), call=exp(-rd * t) * max(f - k, 0))
    d1 = (log(s / k) + (rd - rf + vol * vol / 2) * t) / (vol * sqrt(t))
    d2 = d1 - vol * sqrt(t)
    return dict(
        forward=f,
        put=k * exp(-rd * t) * nd(-d2) - s * exp(-rf * t) * nd(-d1),
        call=s * exp(-rf * t) * nd(d1) - k * exp(-rd * t) * nd(d2),
    )


def exposure(flows):
    ids = set()
    buckets = {}
    excluded = []
    for f in flows:
        if f["id"] in ids:
            raise ValueError("duplicate cashflow id")
        ids.add(f["id"])
        date.fromisoformat(f["date"])
        if f["currency"] != "USD":
            raise ValueError("MVP accepts USD only")
        positive(f["amount"], "amount", True)
        positive(f.get("settled", 0), "settled", True)
        if f.get("settled", 0) > f["amount"]:
            raise ValueError("settlement exceeds original amount")
        if f["status"] not in ["confirmed", "highly_probable", "forecast", "cancelled"]:
            raise ValueError("unknown cashflow status")
        if f["status"] != "confirmed" or f.get("restricted", False):
            excluded.append(f["id"])
            continue
        if f["direction"] not in ["receivable", "payable"]:
            raise ValueError("direction invalid")
        b = buckets.setdefault(f["date"], dict(receivable=0, payable=0))
        b[f["direction"]] += f["amount"] - f.get("settled", 0)
    for b in buckets.values():
        b.update(natural=min(b.values()), net=b["receivable"] - b["payable"])
    return dict(
        by_date=buckets,
        excluded=excluded,
        policy="Exact-date USD netting only; balances must be separately allocated",
    )


def profit(st, e, c, nf, no, f, k, p, t=0, rd=0):
    return (
        e * st - c + nf * (f - st) + no * max(k - st, 0) - no * p * (exp(rd * t) if rd * t else 1)
    )


def risk(profits, target, alpha=0.95):
    if not profits or not 0 < alpha < 1:
        raise ValueError("invalid sample or confidence")
    losses = sorted([max(target - x, 0) for x in profits], reverse=True)
    mass = (1 - alpha) * len(losses)
    whole = int(mass)
    fraction = mass - whole
    es = (sum(losses[:whole]) + (fraction * losses[whole] if fraction > 1e-10 else 0)) / mass
    # Empirical lower quantile: generalized inverse CDF, not inclusive-tail mean.
    ordered = sorted(losses)
    var = ordered[max(0, ceil(alpha * len(ordered)) - 1)]
    return dict(
        target_shortfall_var=var,
        target_shortfall_cvar=es,
        mean_profit=sum(profits) / len(profits),
        target_hit=sum(x >= target for x in profits) / len(profits),
        minimum_sample_profit=min(profits),
    )


def scenarios(s, mu, vol, t, n=2000, seed=3210):
    positive(s, "spot")
    positive(vol, "vol", True)
    positive(t, "tenor", True)
    if n < 10 or n > 100000:
        raise ValueError("scenario count out of bounds")
    rng = Random(seed)
    return [s * exp((mu - vol * vol / 2) * t + vol * sqrt(t) * rng.gauss(0, 1)) for _ in range(n)]


def optimize(
    samples,
    e,
    c,
    f,
    k,
    p,
    budget,
    liquidity,
    target,
    max_ratio=1,
    margin=0.05,
    spot=7.2,
    grid=20,
    existing=0,
):
    for x, n in [
        (e, "exposure"),
        (budget, "premium budget"),
        (liquidity, "liquidity"),
        (existing, "existing"),
    ]:
        positive(x, n, True)
    if not 0 <= max_ratio <= 1 or not 0 <= margin <= 1:
        raise ValueError("invalid ratio")
    available = e * max_ratio - existing
    if available < 0:
        return dict(status="overhedged", candidates=[])
    cand = []
    for i in range(grid + 1):
        for j in range(grid + 1 - i):
            nf = available * i / grid
            no = available * j / grid
            premium = no * p
            cash = premium + nf * spot * margin
            if premium > budget + 1e-8 or cash > liquidity + 1e-8:
                continue
            profits = [profit(st, e, c, nf, no, f, k, p) for st in samples]
            cand.append(
                dict(
                    forward=nf,
                    option=no,
                    premium=premium,
                    initial_liquidity=cash,
                    **risk(profits, target)
                )
            )
    cand.sort(key=lambda r: (r["target_shortfall_cvar"], r["premium"], r["forward"] + r["option"]))
    return dict(
        status="finite_grid_optimal" if cand else "infeasible",
        best=cand[0] if cand else None,
        candidates=cand[:5],
        grid=grid,
        scope="MVP single maturity, initial liquidity proxy; future margin calls not modeled",
    )


def monitor(flows, contract, exercise=False):
    if contract["state"] not in ["Active", "Confirmed", "Partially Settled"]:
        return []
    x = exposure(flows)
    available = max(0, x["by_date"].get(contract["maturity"], {}).get("net", 0))
    remaining = max(0, contract["notional"] - contract.get("settled", 0))
    alerts = []
    required = remaining if contract["type"] == "forward" or exercise else 0
    if contract["settlement"] == "physical" and required > available:
        alerts.append(
            dict(
                type="Delivery Shortfall",
                amount=required - available,
                currency="USD",
                date=contract["maturity"],
                conditional=contract["type"] == "put",
            )
        )
    if contract["type"] == "put" and not exercise and remaining > available:
        alerts.append(
            dict(
                type="Conditional exercise shortfall",
                amount=remaining - available,
                currency="USD",
                date=contract["maturity"],
                note="Long option is a right. Confirm exercise and partial-exercise terms with bank.",
            )
        )
    if any(f["status"] == "cancelled" for f in flows):
        alerts.append(
            dict(
                type="Cancelled Order",
                note="Reconcile contract allocations; cancelled orders do not cancel bank contracts.",
            )
        )
    if any(f["date"] > contract["maturity"] and f["direction"] == "receivable" for f in flows):
        alerts.append(dict(type="Maturity Mismatch", date=contract["maturity"]))
    return alerts


def analyze(data):
    e = float(data.get("exposure", 800000))
    c = float(data.get("cost", 5200000))
    s = float(data.get("spot", 7.2))
    k = float(data.get("strike", 7.2))
    f = float(data.get("forward", 7.18))
    p = float(data.get("premium", 0.06))
    t = 90 / 365
    for x, n, z in [
        (e, "exposure", True),
        (c, "cost", True),
        (f, "forward", False),
        (p, "premium", True),
    ]:
        positive(x, n, z)
    prices = pricing(s, k, 0.02, 0.04, t, 0.06)
    sample = scenarios(s, 0, 0.06, t, 1000, 3210)
    test = scenarios(s, 0, 0.06, t, 2000, 3211)
    opt = optimize(
        sample,
        e,
        c,
        f,
        k,
        p,
        float(data.get("budget", 35000)),
        float(data.get("liquidity", 200000)),
        500000,
        0.7,
        grid=20,
    )
    rows = [
        dict(
            fx=st,
            unhedged=profit(st, e, c, 0, 0, f, k, p),
            forward70=profit(st, e, c, 0.7 * e, 0, f, k, p),
            option70=profit(st, e, c, 0, 0.7 * e, f, k, p),
        )
        for st in [6.9, 7.2, 7.5]
    ]
    result = dict(
        model_version=VERSION,
        data_type="Synthetic teaching example; not live quotes",
        seed_train=3210,
        seed_test=3211,
        pricing=prices,
        illustrative_forward=f,
        illustrative_premium=p,
        strategies=rows,
        optimization=opt,
    )
    if opt.get("best"):
        best = opt["best"]
        result["synthetic_holdout"] = risk(
            [profit(st, e, c, best["forward"], best["option"], f, k, p) for st in test], 500000
        )
    result["input_hash"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return result
