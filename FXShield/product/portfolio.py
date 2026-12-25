"""CQO V1.3 teaching scenarios. No I/O during valuation; dates and times in Beijing."""

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal as D, ROUND_CEILING
from math import exp, sqrt, fsum, isfinite
from random import Random
import json, math
from pathlib import Path
import quant_engine as q

VERSION = "cqo-v1.3.cto.2"
ROOT = Path(__file__).resolve().parents[1] / "examples"


def example():
    return json.loads((ROOT / "CQO_V13.json").read_text(encoding="utf8"))


def num(x, low=0, high=1e14):
    return q.number(x, "数值缺失或超出范围", low, high)


def rate(x):
    return num(x, 1e-8, 1000)


def day(x):
    return date.fromisoformat(x[:10]).isoformat()


def clock(x):
    return bool(
        x and len(x) in (16, 19) and datetime.fromisoformat(x).strftime("%Y-%m-%dT%H:%M") == x[:16]
    )


def paths(b, dates):
    dates = sorted(set(dates))
    if not dates or dates[0] <= b["valuation"] or len(dates) > 512:
        raise ValueError("请确认未来日期范围")
    fixed = b.get("fixed")
    if fixed is not None:
        if not 1 <= len(fixed) <= 1000:
            raise ValueError("固定路径数")
        return {d: [rate(p[d]) for p in fixed] for d in dates}, dict(
            kind="fixed", dates=dates, n=len(fixed)
        )
    n = b.get("n", 10000)
    seed = b.get("seed", 3210)
    if type(n) != int or type(seed) != int or not 10 <= n <= 50000 or n * len(dates) > 3000000:
        raise ValueError("模拟规模或种子")
    rng = Random(seed)
    prev = b["valuation"]
    s = rate(b["spot"])
    vol = num(b["sigma"], 0, 2)
    mu = num(b.get("mu", 0), -1, 1)
    if b.get("risk_source") not in ("synthetic", "FRED"):
        raise ValueError("风险波动率来源")
    a = [s] * n
    out = {}
    for d in dates:
        t = (date.fromisoformat(d) - date.fromisoformat(prev)).days / 365
        drift = (mu - vol * vol / 2) * t
        scale = vol * sqrt(t)
        a = [v * exp(drift + scale * rng.gauss(0, 1)) for v in a]
        out[d] = a
        prev = d
    return out, dict(
        kind="GBM",
        rng="Python Random.gauss, date-major ACT/365F",
        dates=dates,
        n=n,
        seed=seed,
        mu=mu,
        sigma=vol,
        spot=s,
        source=b["risk_source"],
        vintage=b.get("vintage"),
    )


def split(p):
    original = D(str(num(p["original"], 1e-10)))
    paid = D(0)
    gross = 0
    known = True
    seen = set()
    for e in p["settlements"]:
        if e["id"] in seen or e["status"] not in ("settled", "terminated"):
            raise ValueError("结清记录")
        seen.add(e["id"])
        day(e["date"])
        amt = D(str(num(e["principal"], 1e-10)))
        paid += amt
        if e.get("gross") is not None:
            gross += num(e["gross"], -1e14)
        elif e.get("reference") is not None and e.get("price") is not None:
            gross += float(amt) * (rate(e["price"]) - rate(e["reference"]))
        else:
            known = False
        if e.get("fee") is None:
            known = False
        else:
            gross -= num(e["fee"])
    if paid > original:
        raise ValueError("结清超过原始本金")
    total = D(str(num(p["total_fee"])))
    if (
        p.get("paid") is not None
        and p.get("unpaid") is not None
        and D(str(num(p["paid"]))) + D(str(num(p["unpaid"]))) > total
    ):
        raise ValueError("已付及未付费用不得重复")
    assigned = (
        D(str(num(p["settled_fee"], 0, float(total))))
        if p.get("settled_fee") is not None
        else total * paid / original
    )
    return dict(
        remaining=float(original - paid),
        settled_fee=float(assigned),
        profit_fees=float(total - assigned),
        realized=gross - float(assigned) if known else None,
        unpaid=p.get("unpaid"),
    )


def positions(b):
    out = []
    seen = set()
    for src in b["positions"]:
        p = src.copy()
        if p.get("matches") and set(p["matches"]) - {f["id"] for f in b["flows"]}:
            raise ValueError("未知匹配现金流")
        if p.get("settled") is True and p.get("remaining"):
            raise ValueError("已结清头寸请先核对剩余本金")
        if p["id"] in seen or p["id"].startswith("new:"):
            raise ValueError("重复头寸")
        seen.add(p["id"])
        if "settlements" in p:
            if any(day(e["date"]) > b["valuation"] for e in p["settlements"]):
                raise ValueError("未来结清")
            updated = split(p)
            if p.get("remaining") is not None and num(p["remaining"]) != updated["remaining"]:
                raise ValueError("结清与剩余本金不符")
            p.update(updated)
        if p.get("direction", {"forward": "sell_usd", "put": "long_put"}.get(p["instrument"])) != {
            "forward": "sell_usd",
            "put": "long_put",
        }.get(p["instrument"]):
            raise ValueError("不支持的头寸方向")
        if p["instrument"] not in ("forward", "put") or p["settlement"] not in (
            "physical",
            "cash",
            "cash_cny",
            "net_cny",
        ):
            raise ValueError("头寸类型或结算方式")
        rate(p["strike" if p["instrument"] == "put" else "forward"])
        num(p["remaining"])
        day(p["maturity"])
        out.append(p)
    return out


def grid(limit, n, unit=None):
    if n not in (10, 20, 40):
        raise ValueError("网格")
    limit = D(str(limit))
    step = limit / n
    if unit is not None:
        unit = D(str(num(unit, 1e-8)))
    vals = [step * i if unit is None else (step * i // unit) * unit for i in range(n + 1)]
    return sorted(
        {
            (float(x), float(y))
            for i, x in enumerate(vals)
            for y in vals[: n - i + 1]
            if x + y <= limit
        }
    )


def rank(r):
    return r["cvar95"], r["premium"], r["xf"] + r["xp"], r["xf"]


def margin(rule, principal):
    cc = rule["currency"]
    if cc not in ("CNY", "USD"):
        raise ValueError("保证金币种")
    if rule.get("amount") is not None:
        return cc, num(rule["amount"])
    base = {"USD": "principal", "CNY": "converted"}[cc]
    if rule["base"] != base:
        raise ValueError("保证金基数")
    return cc, num(rule["ratio"], 0, 1) * principal * (
        rate(rule["reference"]) if cc == "CNY" else 1
    )


def exercise(p, s, stress):
    if p["instrument"] == "forward":
        return 1
    if p.get("exercise_confirmed") is True:
        return num(p["exercise_ratio"], 0, 1)
    fraction = stress.get("exercise", {}).get(p["id"])
    if fraction is not None:
        return num(fraction, 0, 1)
    if s is None:
        raise ValueError("行权情景待补")
    return int(s < rate(p["strike"]))


def funding(b, ps, stress, xf=0, xp=0):
    events = []
    pending = []
    alloc = []
    bal = {}
    floor = {}
    gap = {}
    timeline = []

    def add(cc, at, value, ref, conditional=False, priority=1):
        if cc not in ("USD", "CNY"):
            raise ValueError("币种")
        if not value:
            return
        if (
            not clock(at)
            or cc not in bal
            or datetime.fromisoformat(at) <= datetime.fromisoformat(b["opening"][cc]["at"])
        ):
            pending.append(ref + " · 可用时点或期初待核对")
            return
        events.append((at[:16] + (at[16:] or ":00"), priority, conditional, ref, cc, value))

    for cc in ("USD", "CNY"):
        op = b.get("opening", {}).get(cc, {})
        if (
            any(op.get(k) is None for k in ("at", "balance", "minimum"))
            or not clock(op["at"])
            or day(op["at"]) > b["valuation"]
        ):
            pending.append(cc + " 期初、时点及底线")
            continue
        bal[cc] = num(op["balance"], -1e14)
        floor[cc] = num(op["minimum"], -1e14)
        gap[cc] = max(0, floor[cc] - bal[cc])
    moved = stress.get("move", {})
    if set(moved) - {f["id"] for f in b["flows"]}:
        raise ValueError("未知延期收付款")
    for f in b["flows"]:
        add(
            "USD",
            moved.get(f["id"], f["at"]),
            num(f["usd"], -1e14),
            f["id"],
            priority=0 if stress.get("pay_first") and float(f["usd"]) < 0 else 1,
        )
    if (
        b.get("cost_in_opening") is not True
        and b.get("cost_at")
        and any(
            ev.get("currency") == "CNY"
            and ev.get("kind") == "out"
            and ev.get("at") == b["cost_at"]
            and ev.get("amount") is not None
            and b.get("cost") is not None
            and num(ev["amount"]) == num(b["cost"])
            for ev in b.get("events", [])
        )
    ):
        raise ValueError("经营成本疑似重复，请核对资金事件")
    if b.get("cost_in_opening") is not True:
        if b.get("cost") is None:
            pending.append("人民币成本支付安排")
        else:
            add("CNY", b.get("cost_at"), -num(b["cost"]), "经营成本")
    holds = {}
    event_ids = set()
    for ev in sorted(b.get("events", []), key=lambda e: e["at"]):
        if ev["id"] in event_ids:
            raise ValueError("重复资金事件")
        event_ids.add(ev["id"])
        if ev.get("status") not in (
            "expected",
            "confirmed",
            "restricted",
            "forecast",
            "cancelled",
            None,
        ):
            pending.append("资金状态待核对")
            continue
        if ev["kind"] in ("hold", "release"):
            ref = (ev["currency"], ev["hold_id"])
            if ev["kind"] == "hold":
                if ref in holds:
                    raise ValueError("重复占用")
                holds[ref] = num(ev["amount"])
            else:
                if num(ev["amount"]) > holds.get(ref, 0):
                    raise ValueError("释放金额超过已知占用")
                holds[ref] -= num(ev["amount"])
        if (
            ev.get("in_opening") is True
            or ev.get("status") in ("forecast", "cancelled")
            or ev.get("status") == "restricted"
            and ev["kind"] == "in"
        ):
            continue
        if ev["kind"] not in ("out", "in", "hold", "release"):
            raise ValueError("事件类型")
        add(
            ev["currency"],
            ev["at"],
            num(ev["amount"]) * (1 if ev["kind"] in ("in", "release") else -1),
            ev["id"],
        )
    candidates = []
    if xf + xp:
        if xp:
            add("CNY", b.get("premium_at"), -xp * num(b["premium"]), "新增权利金")
        add("CNY", b.get("fee_at"), -num(b["fee"]), "新增交易费")
        rule = stress.get("margin", b.get("margin"))
        if not rule:
            pending.append("保证金待确认")
        else:
            cc, v = margin(rule, xf + xp)
            add(cc, rule.get("hold_at"), -v, "保证金占用")
            if v and rule.get("release_at"):
                if not rule.get("hold_at") or rule["release_at"] <= rule["hold_at"]:
                    raise ValueError("释放时点")
                add(cc, rule["release_at"], v, "保证金释放")
        for kind, x in [("forward", xf), ("put", xp)]:
            if x:
                candidates.append(
                    dict(
                        id="new:" + kind,
                        instrument=kind,
                        remaining=x,
                        maturity=b["maturity"],
                        settlement="physical",
                        settle_at=b.get("delivery_at"),
                        cny_at=b.get("cny_at", b.get("delivery_at")),
                        forward=b["forward"],
                        strike=b["strike"],
                        unpaid=0,
                    )
                )
    for p in ps + candidates:
        key = p["id"]
        qty = num(p["remaining"])
        put = p["instrument"] == "put"
        if p.get("unpaid") is None:
            pending.append(key + " 待付费用")
        else:
            add("CNY", p.get("pay_at"), -num(p["unpaid"]), key + ":费用")
        if not qty:
            continue
        if p.get("fixed") and p.get("fixing_date", "") > b["valuation"]:
            raise ValueError("未来实际定盘")
        conditional = put and p.get("exercise_confirmed") is not True
        if conditional and stress.get("mandatory_only"):
            continue
        physical = p["settlement"] == "physical"
        dt = p["maturity"] if physical else p.get("fixing_date")
        s = p.get("fix") if p.get("fixed") is True else stress.get("rates", {}).get(dt)
        if s is not None:
            s = rate(s)
        if not physical and (
            not dt
            or not p.get("fixing_rule")
            or s is None
            or p.get("settlement_currency") != "CNY"
            or p.get("formula") != "Q*(F-fix)"
            or put
        ):
            pending.append(key + " 合同定盘条款")
            continue
        if conditional and s is None and key not in stress.get("exercise", {}):
            pending.append(key + " 行权条件")
            continue
        qty *= exercise(p, s, stress)
        px = rate(p["strike"] if put else p["forward"])
        if physical:
            add("USD", p.get("settle_at"), -qty, key, conditional, 2)
            add("CNY", p.get("cny_at"), qty * px, key, conditional, 3)
        else:
            add("CNY", p.get("settle_at"), qty * (px - s), key, conditional, 2)
    reserved = dict(stress.get("dedicated", b.get("dedicated", {})))
    if reserved and "USD" in bal:
        if set(reserved) - {p["id"] for p in ps + candidates}:
            raise ValueError("专属资金关联")
        bal["USD"] -= sum(num(x) for x in reserved.values())
        if bal["USD"] < floor["USD"]:
            raise ValueError("专属资金超过可用余额")
    # Cash timeline is chronological. Reserve mandatory delivery capacity before conditional use.
    ordered = sorted(events)
    reserve = {}
    simultaneous = defaultdict(set)
    for at, priority, cond, key, cc, v in ordered:
        simultaneous[cc, at].add(v > 0)
    if not stress.get("pay_first") and any(len(signs) > 1 for signs in simultaneous.values()):
        pending.append("同一时点收付顺序待确认")
    if stress.get("pay_first"):
        ordered.sort(key=lambda t: (t[0], t[-1] > 0, t[1], t[2], t[3]))
    required = 0
    for i in range(len(ordered) - 1, -1, -1):
        at, priority, cond, key, cc, v = ordered[i]
        if cc != "USD":
            continue
        if cond:
            reserve[i] = required
        else:
            required = max(
                0, required - v - num(reserved.get(key, 0)) if priority == 2 else required - v
            )
    shared = bal.get("USD", 0)
    for i, (at, priority, cond, key, cc, v) in enumerate(ordered):
        if cc == "USD" and priority == 2:
            exclusive = min(-v, num(reserved.pop(key, 0)))
            bal[cc] += exclusive
            used = exclusive + min(-v - exclusive, max(0, shared - floor[cc] - reserve.get(i, 0)))
            shared -= used - exclusive
            alloc.append(
                dict(
                    id=key,
                    at=at,
                    allocated=used,
                    gap=-v - used,
                    conditional=cond,
                    dedicated=exclusive,
                )
            )
        elif cc == "USD":
            shared += v
        bal[cc] += v
        short = max(0, floor[cc] - bal[cc])
        gap[cc] = max(short, gap[cc])
        timeline.append(
            dict(at=at, currency=cc, id=key, change=v, balance=bal[cc], gap=short, conditional=cond)
        )
    return dict(
        name=stress["name"],
        gap=gap,
        allocations=alloc,
        timeline=timeline,
        pending=sorted(set(pending)),
        feasible=not pending and not any(gap.values()),
    )


def exposure(b, ps):
    dates = defaultdict(lambda: dict(net=0, existing=0))
    ids = set()
    for f in b["flows"]:
        if f["id"] in ids:
            raise ValueError("重复经营记录")
        ids.add(f["id"])
        dates[day(f["at"])]["net"] += num(f["usd"], -1e14)
    for p in ps:
        dates[p["maturity"]]["existing"] += num(p["remaining"])
    for row in dates.values():
        row["eligible"] = max(row["net"], 0)
        cap = (
            D(str(row["eligible"])) * D(str(num(b["coverage"], 0, 1))) - D(str(row["existing"]))
            if b.get("coverage") is not None
            else None
        )
        row.update(
            qmax=float(max(0, cap)) if cap is not None else None,
            excess=float(max(0, -cap)) if cap is not None else None,
        )
    return dict(sorted(dates.items()))


def monitor(b, ps):
    base = funding(b, ps, dict(name="已确认义务", mandatory_only=True))
    books = [funding(b, ps, s) for s in b.get("stresses", [])]
    alerts = {}
    window = num(b.get("window", 3), 0, 365)

    def note(level, rule, ref, at, cc=None, amt=None, stress=False):
        maturity = next((p["maturity"] for p in ps if p["id"] == ref), at[:10])
        key = (ref, rule, maturity)
        if key not in alerts or (amt or 0) > (alerts[key]["amount"] or 0):
            alerts[key] = dict(
                level=level,
                rule=rule,
                id=ref,
                delivery=maturity,
                at=min(at, alerts.get(key, {}).get("at", at)),
                currency=cc,
                amount=amt,
                stress=stress,
                version=b.get("revision", VERSION),
                status="open",
            )

    for book in [base] + books:
        stress = book is not base
        for t in book["timeline"]:
            if (
                t["gap"]
                and t["change"] < 0
                and not any(a["id"] == t["id"] and not a["gap"] for a in book["allocations"])
            ):
                note(
                    "中" if stress else "高",
                    "压力不足" if stress else "强制不足",
                    t["id"],
                    t["at"],
                    t["currency"],
                    t["gap"],
                    stress,
                )
        for cc, g in book["gap"].items():
            if g and not any(t["currency"] == cc and t["gap"] for t in book["timeline"]):
                note("中" if stress else "高", "期初不足", cc, b["valuation"], cc, g, stress)
        for reason in book["pending"]:
            note("待确认", reason, "资金", b["valuation"])
    for p in ps:
        if not p["remaining"]:
            continue
        d = p["maturity"]
        left = (date.fromisoformat(d) - date.fromisoformat(b["valuation"])).days
        if p["instrument"] == "put" and p.get("exercise_confirmed") is not True:
            note("待确认", "行权决定", p["id"], d)
        if left < 0:
            note("待确认", "到期未核销", p["id"], d)
        if p.get("mismatch") or any(
            f["at"] > (p.get("settle_at") or d)
            for f in b["flows"]
            if f["id"] in p.get("matches", {})
        ):
            note("中", "期限错配", p["id"], d)
        if 0 <= left <= window and not alerts and base["feasible"]:
            note("提示", "临近交割", p["id"], d)
    return dict(mandatory=base, stresses=books, alerts=list(alerts.values()))


def economics(b, ps, extra=()):
    flows = {f["id"]: f for f in b["flows"]}
    weights = defaultdict(float)
    matched = defaultdict(float)
    for f in flows.values():
        d = day(f.get("exchange_date", f["at"]))
        if d < day(f["at"]) and float(f["usd"]) > 0:
            raise ValueError("换汇早于到账")
        weights[d] += float(f["usd"])
    dates = set(weights) | set(extra) | {day(f["at"]) for f in flows.values()}
    fees = num(b["cost"])
    real = b.get("realized_operating")
    if real is not None:
        real = num(real, -1e14)
    for p in ps:
        if p.get("realized") is None and p.get("original", p["remaining"]) != p["remaining"]:
            real = None
        elif real is not None:
            real += num(p.get("realized", 0), -1e14)
        fees += num(p["profit_fees"])
        if not p["remaining"]:
            continue
        if p.get("allocated") is not None and num(p["allocated"]) != num(p["remaining"]):
            raise ValueError("剩余本金分配冲突")
        physical = p["settlement"] == "physical"
        if physical:
            dt = day(p.get("settle_at") or p["maturity"])
            if dt != p["maturity"] and p["instrument"] == "put":
                raise ValueError("非同日行权交割待核对")
            if not p.get("matches") and (
                dt != p["maturity"]
                or sum(
                    float(f["usd"])
                    for f in flows.values()
                    if day(f.get("exchange_date", f["at"])) == dt
                )
                < float(p["remaining"])
            ):
                raise ValueError("请证明交割本金与资金来源匹配")
            if (
                p.get("matches")
                and abs(sum(num(x) for x in p["matches"].values()) - float(p["remaining"])) > 1e-7
            ):
                raise ValueError("匹配本金")
            for k, x in p.get("matches", {}).items():
                f = flows[k]
                matched[k] += num(x)
                if matched[k] > float(f["usd"]) or f["at"] > p["settle_at"]:
                    raise ValueError("交割资金冲突")
                src = day(f.get("exchange_date", f["at"]))
                if src != dt and not (clock(f["at"]) and clock(p["settle_at"])):
                    raise ValueError("交割时点未确认")
                weights[src] -= num(x)
                weights[dt] += num(x)
        else:
            if (
                p["instrument"] != "forward"
                or p.get("settlement_currency") != "CNY"
                or not p.get("fixing_rule")
                or p.get("formula") != "Q*(F-fix)"
            ):
                raise ValueError("差额结算条款")
            dt = p["fixing_date"]
            if p.get("fixed") is True:
                if dt > b["valuation"]:
                    raise ValueError("未来定盘")
                rate(p["fix"])
                continue
        dates.add(dt)
    for dt in weights:
        committed = sum(
            num(p["remaining"])
            for p in ps
            if p["settlement"] == "physical" and day(p.get("settle_at") or p["maturity"]) == dt
        )
        if committed and committed > weights[dt] + 1e-8:
            raise ValueError("跨头寸交割资金匹配冲突")
    series, meta = paths(b, dates)
    operating = [fsum(w * series[d][j] for d, w in weights.items()) for j in range(meta["n"])]
    hedge = [0.0] * len(operating)
    for p in ps:
        qty = num(p["remaining"])
        if not qty:
            continue
        physical = p["settlement"] == "physical"
        put = p["instrument"] == "put"
        dt = day(p.get("settle_at") or p["maturity"]) if physical else p["fixing_date"]
        values = (
            series[dt] if physical or p.get("fixed") is not True else [rate(p["fix"])] * len(hedge)
        )
        px = rate(p["strike"] if put else p["forward"])
        for j, s in enumerate(values):
            hedge[j] += qty * (px - s) * exercise(p, s, {})
    return series, meta, operating, hedge, [v - fees + h for v, h in zip(operating, hedge)], real


def metrics(a, target):
    return dict(q.risk(a, target), mean_shortfall=fsum(max(0, target - x) for x in a) / len(a))


def evaluate(b, ps, series, base, target, xf, xp, cap, full=True):
    s = series[b["maturity"]]
    price = rate(b["forward"])
    strike = rate(b["strike"])
    fee = num(b["fee"]) if xf + xp else 0
    premium = xp * num(b["premium"])
    profits = [
        v + xf * (price - x) + xp * max(0, strike - x) - premium - fee for v, x in zip(base, s)
    ]
    books = [funding(b, ps, stress, xf, xp) for stress in b["stresses"]]
    rejected = []
    if xf + xp > cap + 1e-8:
        rejected.append("覆盖")
    if b.get("unlimited") is not True and premium > num(b["budget"]) + 1e-8:
        rejected.append("预算")
    if not books or any(t["pending"] for t in books):
        rejected.append("资金待确认")
    if any(any(t["gap"].values()) for t in books):
        rejected.append("资金缺口")
    if b.get("floor") is not None:
        if not b.get("floor_paths"):
            raise ValueError("请指定硬底线利润路径")
        ss, _, _, _, v, _ = economics(dict(b, fixed=b["floor_paths"]), ps, [b["maturity"]])
        if min(
            a + xf * (price - x) + xp * max(0, strike - x) - premium - fee
            for a, x in zip(v, ss[b["maturity"]])
        ) + (0 if b["target_basis"] == "remaining" else num(b["target"], -1e14) - target) < num(
            b["floor"], -1e14
        ):
            rejected.append("利润底线")
    a = sorted(profits)
    k, r = divmod(len(a), 20)
    tail = (fsum(max(target - a[i], 0) for i in range(k)) + r / 20 * max(target - a[k], 0)) / (
        len(a) / 20
    )
    result = dict(xf=xf, xp=xp, premium=premium, fee=fee, cvar95=tail, rejected=rejected)
    if full:
        result.update(
            metrics(profits, target), books=books, profits=profits if "fixed" in b else None
        )
    return result


def solve(b, ps, series, base, target, cap):
    if b.get("unlimited") is True and b.get("budget") is not None:
        raise ValueError("预算口径冲突")
    if b.get("quote_source") not in ("simulated", "anonymous"):
        raise ValueError("请确认报价来源")
    if b.get("delivery_at") and day(b["delivery_at"]) != b["maturity"]:
        raise ValueError("新增交割期限不一致")
    candidates = grid(cap, b.get("grid", 20), b.get("unit"))
    ok = []
    counts = defaultdict(int)
    for f, p in candidates:
        x = evaluate(b, ps, series, base, target, f, p, cap, False)
        if not x["rejected"]:
            ok.append(x)
        for reason in x["rejected"]:
            counts[reason] += 1
    ok.sort(key=rank)
    winner = (
        evaluate(b, ps, series, base, target, ok[0]["xf"], ok[0]["xp"], cap)
        if ok and not counts.get("资金待确认")
        else None
    )
    return dict(
        status="FUNDING_PENDING" if counts.get("资金待确认") else "SUCCESS" if ok else "INFEASIBLE",
        candidates=len(candidates),
        feasible=len(ok),
        rejected=dict(counts),
        top=ok[:3],
        best=winner,
    )


def analyze(task, b):
    ps = positions(b)
    dates = exposure(b, ps)
    if task in ("profit", "optimization", "payment_terms", "order_price") and not b["flows"]:
        raise ValueError("缺少经营现金流")
    result = dict(version=VERSION, status="SUCCESS", dates=dates, positions=ps)
    if task == "exposure":
        return result
    if task == "position_monitor":
        result.update(monitor(b, ps))
        for d, v in dates.items():
            if v["excess"]:
                result["alerts"].append(
                    dict(
                        level="中",
                        rule="覆盖超额",
                        at=d,
                        delivery=d,
                        id=d,
                        currency="USD",
                        amount=v["excess"],
                        stress=False,
                        version=b.get("revision", VERSION),
                        status="open",
                    )
                )
        return result
    if task == "payment_terms":
        plans = b["alternatives"]
        out = []
        if not 2 <= len(plans) <= 8:
            raise ValueError("请提供两至八套账期安排")
        for plan in plans:
            changes = plan["move"]
            if set(changes) - {f["id"] for f in b["flows"] if float(f["usd"]) > 0}:
                raise ValueError("非应收账期")
            rows = [
                dict(
                    f,
                    at=changes.get(f["id"], f["at"]),
                    usd=float(f["usd"])
                    * (1 - num(plan.get("discount", 0), 0, 1) if f["id"] in changes else 1),
                )
                for f in b["flows"]
            ]
            trial = dict(b, flows=rows)
            r = analyze("profit", trial)
            pv = fsum(
                f["usd"]
                / (1 + num(b["funding_rate"], -0.999999, 100))
                ** (
                    (date.fromisoformat(day(f["at"])) - date.fromisoformat(b["valuation"])).days
                    / 365
                )
                for f in rows
                if f["usd"] > 0
            )
            out.append(
                dict(
                    name=plan["name"],
                    pv_usd=pv,
                    pv_cny=pv * rate(b["spot"]),
                    risk=r["risk"],
                    paths=r["paths"],
                    funding=monitor(trial, ps),
                )
            )
        return dict(result, plans=out)
    opt = task == "optimization"
    extra = [b["maturity"]] if opt else []
    s, meta, ops, hedge, base, real = economics(b, ps, extra)
    target = num(b["target"], -1e14)
    if b["target_basis"] == "lifecycle":
        if real is None:
            raise ValueError("全生命周期目标需要已实现利润")
        target -= real
    elif b["target_basis"] != "remaining":
        raise ValueError("目标口径")
    result.update(
        paths=meta,
        risk=metrics(base, target),
        realized=real,
        remaining_target=target,
        lifecycle=metrics([real + x for x in base], target + real) if real is not None else None,
        histogram=q.histogram(base),
    )
    if meta["kind"] == "fixed":
        result["fixed"] = [
            dict(
                operating=o,
                hedge=h,
                profit=v,
                shortfall=max(0, target - v),
                lifecycle=None if real is None else v + real,
            )
            for o, h, v in zip(ops, hedge, base)
        ]
    if task == "order_price":
        if not b.get("fixed"):
            raise ValueError("压力报价需要固定路径")
        flow = next(f for f in b["flows"] if f["id"] == b["quote_flow"] and float(f["usd"]) > 0)
        fx = s[day(flow.get("exchange_date", flow["at"]))]
        minimum = max(0, max(float(flow["usd"]) + (target - x) / y for x, y in zip(base, fx)))
        result["minimum_usd"] = float(D(str(minimum)).quantize(D(".01"), rounding=ROUND_CEILING))
        if ps:
            lo = num(b["lower"])
            hi = num(b["upper"], lo)
            step = num(b["step"], 1e-8)
            bound = max(
                minimum,
                float(flow["usd"])
                + dates[day(flow["at"])]["existing"]
                - dates[day(flow["at"])]["net"],
                sum(num(p.get("matches", {}).get(flow["id"], 0)) for p in ps),
            )
            price = lo + max(0, math.ceil((bound - lo) / step)) * step
            if price > hi:
                result.update(status="INFEASIBLE", minimum_usd=None)
            else:
                result["minimum_usd"] = price
    if opt:
        d = b["maturity"]
        bucket = dates[d]
        cap = bucket["qmax"]
        if any(
            p.get("matches")
            and any(day(f["at"]) == d and f["id"] in p["matches"] for f in b["flows"])
            and p["maturity"] != d
            for p in ps
        ):
            raise ValueError("已跨期分配本金需先核对")
        if cap is None:
            raise ValueError("覆盖比例")
        if bucket["excess"]:
            return dict(result, status="EXCESS_EXISTING")
        if any(
            f.get("exchange_date", day(f["at"])) != day(f["at"])
            for f in b["flows"]
            if day(f["at"]) == d
        ):
            raise ValueError("指定期限可用本金需核对")
        if all(b.get(k) is not None for k in ("rd", "rf", "pricing_sigma")):
            result["theoretical"] = q.prices(
                rate(b["spot"]),
                rate(b["strike"]),
                num(b["rd"], -1, 1),
                num(b["rf"], -1, 1),
                (date.fromisoformat(d) - date.fromisoformat(b["valuation"])).days / 365,
                num(b["pricing_sigma"], 0, 2),
                cap,
            )
        if "comparison" in b:
            result["comparison"] = reprice(b, ps, s, base, target, cap)
        result.update(
            quote_source=b["quote_source"], qmax=cap, **solve(b, ps, s, base, target, cap)
        )
    return result


def demo(task):
    b = example()
    d = b["maturity"]
    if task == "optimization":
        b["comparison"] = dict(xf=560000, xp=0, forward=7.16)
    if task == "order_price":
        b["quote_flow"] = "r1"
    if task == "payment_terms":
        b.pop("fixed")
        b["alternatives"] = [
            dict(name="按期", move={}),
            dict(name="分期延期", move=b["stresses"][1]["move"]),
        ]
        b["stresses"] = b["stresses"][:1]
    if task == "position_monitor":
        b["positions"] = [
            dict(
                id="F1",
                instrument="forward",
                remaining=560000,
                settlement="physical",
                maturity=d,
                forward=b["forward"],
                settle_at=b["delivery_at"],
                cny_at=b["delivery_at"],
                unpaid=0,
                profit_fees=0,
                matches={"r1": 560000},
            )
        ]
        b["flows"][1]["at"] = b["stresses"][1]["move"]["r2"]
        b["stresses"] = b["stresses"][1:]
    return b


def partial_demo():
    b = example()
    b["positions"] = [
        dict(
            id="P1",
            instrument="put",
            original=100000,
            settlement="physical",
            maturity=b["maturity"],
            strike=7.2,
            settle_at=b["delivery_at"],
            cny_at=b["delivery_at"],
            total_fee=6000,
            paid=4000,
            unpaid=2000,
            pay_at=b["premium_at"],
            settlements=[
                dict(
                    id="T1", date="2026-11-20", status="settled", principal=40000, gross=8000, fee=0
                )
            ],
        )
    ]
    b["fixed"] = [{b["maturity"]: 7.0}]
    return b


def validate_input(b):
    """Only anonymous economics may enter a saved snapshot."""

    def fields(x, keys):
        if not isinstance(x, dict) or set(x) - set(keys.split()):
            raise ValueError("请仅提供支持的匿名经营字段")

    fields(
        b,
        "valuation maturity spot sigma risk_source pricing_sigma rd rf cost cost_in_opening cost_at target target_basis coverage budget unlimited fee fee_at forward strike premium quote_source margin delivery_at cny_at premium_at opening flows positions fixed stresses realized_operating funding_rate alternatives quote_flow lower upper step floor floor_paths grid unit n seed mu window events dedicated revision budget_fx timing exercise_fraction comparison",
    )
    for k in ("cost_in_opening", "unlimited"):
        if k in b and type(b[k]) != bool:
            raise ValueError("确认项须为布尔值")
    if len(b.get("events", [])) > 1000 or len(b.get("floor_paths", [])) > 20:
        raise ValueError("资金或压力范围过大")
    for f in b["flows"]:
        fields(f, "id usd at exchange_date")
    for p in b["positions"]:
        fields(
            p,
            "id instrument direction settlement remaining maturity allocated forward strike profit_fees unpaid settle_at cny_at exercise_ratio exercise_confirmed pay_at settlement_currency formula fixing_rule fixing_date fixed settled fix assumed_fix original settlements total_fee paid settled_fee matches",
        )
        for k in ("fixed", "settled", "exercise_confirmed"):
            if k in p and type(p[k]) != bool:
                raise ValueError("头寸状态")
        for x in p.get("settlements", []):
            fields(x, "id principal date status price reference cash gross fee flow_id version")
    for x in b.get("events", []):
        fields(x, "at amount currency kind id status in_opening after_opening hold_id")
    fields(b.get("opening", {}), "CNY USD")
    for x in b.get("opening", {}).values():
        fields(x, "at balance minimum")
    for s in b.get("stresses", []):
        fields(s, "name rates move exercise margin pay_first dedicated")
        if "margin" in s:
            fields(s["margin"], "currency amount ratio base reference hold_at release_at")
    if b.get("margin"):
        fields(b["margin"], "currency amount ratio base reference hold_at release_at")
    for a in b.get("alternatives", []):
        fields(a, "name move discount")
    if "comparison" in b:
        fields(b["comparison"], "xf xp forward strike premium")
    if "timing" in b:
        for k, t in b["timing"].items():
            if not clock(t):
                raise ValueError("请录入确切时点")
    for seq in ("fixed", "floor_paths"):
        for row in b.get(seq, []):
            for d, v in row.items():
                if day(d) != d:
                    raise ValueError("路径日期")
                rate(v)


def reprice(b, ps, s, base, target, cap):
    c = b["comparison"]
    xf = num(c["xf"])
    xp = num(c["xp"])
    before = evaluate(b, ps, s, base, target, xf, xp, cap)
    after = evaluate(
        dict(b, **{k: c[k] for k in ("forward", "strike", "premium") if k in c}),
        ps,
        s,
        base,
        target,
        xf,
        xp,
        cap,
    )
    return dict(
        before=before,
        after=after,
        delta=(
            [y - x for x, y in zip(before["profits"], after["profits"])] if "fixed" in b else None
        ),
    )
