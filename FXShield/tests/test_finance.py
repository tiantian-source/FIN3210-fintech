import math, statistics, unittest
from decimal import Decimal as D
from random import Random
from product import portfolio as pf
import quant_engine as q


def compare(test, actual, expected, atol, rtol):
    if type(expected) in (float, int):
        test.assertTrue(
            math.isclose(float(actual), expected, rel_tol=rtol, abs_tol=atol), (actual, expected)
        )
    elif isinstance(expected, dict):
        for k, v in expected.items():
            compare(test, actual[k], v, atol, rtol)
    elif isinstance(expected, list):
        test.assertEqual(len(actual), len(expected))
        for a, b in zip(actual, expected):
            compare(test, a, b, atol, rtol)
    else:
        test.assertEqual(actual, expected)


EVIDENCE = {}


class FormalCQO(unittest.TestCase):
    def setUp(self):
        self.b = pf.example()
        self.d = self.b["maturity"]

    def check(self, source, inputs, actual, expected, atol=1e-7):
        self.assertTrue(source and inputs and actual and expected)
        self.assertTrue(math.isfinite(atol) and atol >= 0)
        compare(self, actual, expected, atol, 0)
        EVIDENCE.setdefault(self._testMethodName, []).append(
            dict(
                source=source,
                inputs=inputs,
                actual=actual,
                expected=expected,
                absolute_tolerance=atol,
                result="PASS",
            )
        )

    def test_forward_formula(self):
        for rd, rf in [(0.02, 0.04), (0.03, 0.03), (-0.01, 0.02)]:
            a = (7.2, 7.2, rd, rf, 90 / 365, 0.06)
            self.check(
                "§6 discount factor ratio",
                a,
                [q.prices(*a)["forward"]],
                [7.2 * math.exp(-rf * a[4]) / math.exp(-rd * a[4])],
                1e-12,
            )

    def test_option_formula(self):
        for k in (7.0, 7.2, 7.4):
            t = 90 / 365
            args = (7.2, k, 0.02, 0.04, t, 0.06)

            # Independent discounted payoff integral, trapezoid on [-9,9].
            def integrand(z):
                st = 7.2 * math.exp((-0.02 - 0.06**2 / 2) * t + 0.06 * math.sqrt(t) * z)
                return max(k - st, 0) * math.exp(-z * z / 2) / math.sqrt(2 * math.pi)

            put = (
                math.exp(-0.02 * t)
                * math.fsum(integrand(i / 4000) for i in range(-36000, 36001))
                / 4000
            )
            self.check("§6 normal quadrature", args, [q.prices(*args)["put"]], [put], 2e-9)

    def test_put_call_parity(self):
        for k in (6.8, 7.2, 7.6):
            a = (7.2, k, 0.02, 0.04, 0.5, 0.19)
            r = q.prices(*a)
            self.check(
                "§19 discounted spot less discounted strike",
                a,
                [r["call"] - r["put"]],
                [7.2 * math.exp(-0.02) - k * math.exp(-0.01)],
                1e-12,
            )

    def test_zero_tenor(self):
        for k in (7, 7.2, 7.5):
            a = (7.2, k, 0.02, 0.04, 0, 0.07)
            r = q.prices(*a)
            self.check(
                "§6 intrinsic",
                a,
                [r["forward"], r["put"], r["call"]],
                [7.2, max(k - 7.2, 0), max(7.2 - k, 0)],
                1e-12,
            )

    def test_zero_volatility(self):
        for k in (7, 7.5):
            a = (7.2, k, 0.02, 0.04, 1, 0)
            r = q.prices(*a)
            pv = k * math.exp(-0.02) - 7.2 * math.exp(-0.04)
            self.check(
                "§6 deterministic PV", a, [r["put"], r["call"]], [max(pv, 0), max(-pv, 0)], 1e-12
            )

    def test_seed_replay(self):
        b = self.b
        b.pop("fixed")
        ds = ["2026-12-25", self.d]
        a, info = pf.paths(b, ds)
        self.assertEqual(a, pf.paths(b, ds[::-1])[0])
        self.assertNotEqual(a, pf.paths(dict(b, seed=42), ds)[0])
        rng = Random(3210)
        levels = [7.2] * 10000
        ref = []
        for days in (30, 60):
            t = days / 365
            levels = [
                x * math.exp(0.06 * math.sqrt(t) * rng.gauss(0, 1) - 0.0018 * t) for x in levels
            ]
            ref.append(levels[0])
        self.check("§15 independent ACT/365F increments", info, [a[d][0] for d in ds], ref, 1e-12)

    def test_convergence(self):
        # Fixed before running: 5 standard errors of mean, 5% relative SD.
        for seed in (3210, 7210):
            n = 50000
            t = 90 / 365
            xs = q.simulate(7.2, 0.06, t, seed, n)
            sd = 7.2 * math.sqrt(math.expm1(0.06**2 * t))
            self.check(
                "§19 GBM first moment",
                dict(seed=seed, n=n, t=t),
                [statistics.fmean(xs)],
                [7.2],
                5 * sd / math.sqrt(n),
            )
            self.check(
                "§19 GBM dispersion",
                dict(seed=seed, n=n, t=t),
                [statistics.stdev(xs)],
                [sd],
                sd * 0.05,
            )

    def test_tail_mass(self):
        for losses, answer in [
            ([50, 40, 30, 20, 10] + [0] * 95, [0, 30]),
            ([100, 20] + [0] * 19, [20, 101 / 1.05]),
            ([30, 0], [30, 30]),
        ]:
            r = q.risk([-x for x in losses], 0)
            self.check("§8 exact worst 5% mass", losses, [r["var95"], r["cvar95"]], answer)

    def test_constraint_feasibility(self):
        b = self.b
        s, _, _, _, base, _ = pf.economics(b, [])
        feasible = []
        total = 0
        for i in range(21):
            for j in range(21 - i):
                f, p = i * 28000, j * 28000
                total += 1
                r = pf.evaluate(b, [], s, base, 500000, f, p, 560000)
                self.assertEqual(not r["rejected"], f + p <= 400000 and p * 0.06 <= 33600)
                if r["rejected"]:
                    continue
                self.assertTrue(
                    all(x["feasible"] and not any(x["gap"].values()) for x in r["books"])
                )
                low = 320000 + D(".28") * f + D(".24") * p
                high = 640000 - D(".12") * f - D(".06") * p
                tail = max(0, 500000 - min(low, high))
                self.assertAlmostEqual(r["cvar95"], float(tail), 6)
                feasible.append((float(tail), p * 0.06, f + p, f))
        z = pf.analyze("optimization", b)
        self.check(
            "§1.4 exhaustive Decimal oracle",
            b,
            [z["candidates"], z["feasible"], *pf.rank(z["best"])],
            [total, len(feasible), *min(feasible)],
        )

    def test_infeasible(self):
        b = dict(self.b, floor=500000, floor_paths=self.b["fixed"])
        r = pf.analyze("optimization", b)
        self.check(
            "§8 even 560k forward at 6.90 only earns 476800",
            b,
            [r["status"], r["feasible"], r["best"]],
            ["INFEASIBLE", 0, None],
        )

    def test_duplicate_coverage(self):
        b = pf.demo("position_monitor")
        p = b["positions"][0]
        b["flows"] = self.b["flows"]
        b["positions"] = [
            dict(p, remaining=350000, matches={"r1": 350000}, id=k) for k in ("A", "B")
        ]
        with self.assertRaisesRegex(ValueError, "资金冲突"):
            pf.analyze("profit", b)
        r = pf.analyze("exposure", b)["dates"][self.d]
        self.check(
            "§15 two allocations exceed one receipt",
            b,
            [r["existing"], r["qmax"], r["excess"]],
            [700000, 0, 140000],
        )

    def test_physical_vs_cash(self):
        b = pf.demo("position_monitor")
        p = b["positions"][0]
        physical = pf.analyze("position_monitor", b)["mandatory"]
        b["opening"]["CNY"]["balance"] = 50000
        p.update(
            settlement="cash",
            formula="Q*(F-fix)",
            settlement_currency="CNY",
            fixing_rule="contract",
            fixed=True,
            fix=7.30,
            fixing_date=b["valuation"],
        )
        cash = pf.analyze("position_monitor", b)["mandatory"]
        self.assertFalse(cash["allocations"])
        self.check(
            "§12 physical USD vs CNY-only 560000*(7.18-7.30)",
            b,
            [physical["gap"]["USD"], cash["gap"]["USD"], cash["gap"]["CNY"]],
            [160000, 0, 17200],
        )

    def test_delay_changes_liquidity(self):
        before, after = [pf.funding(self.b, [], s, 560000) for s in self.b["stresses"]]
        self.check(
            "§14 available 800k then 400k",
            self.b,
            [before["gap"]["USD"], after["gap"]["USD"], before["feasible"], after["feasible"]],
            [0, 160000, True, False],
        )
