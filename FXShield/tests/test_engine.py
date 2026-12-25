import unittest, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import *


class EngineTests(unittest.TestCase):
    def test_case(self):
        r = analyze({})
        for x, y in zip(r["strategies"], [476800, 548800, 620800]):
            self.assertAlmostEqual(x["forward70"], y)
        for x, y in zip(r["strategies"], [454400, 526400, 766400]):
            self.assertAlmostEqual(x["option70"], y)

    def test_parity(self):
        for vol in [0, 0.06, 1]:
            p = pricing(7.2, 7.1, 0.02, 0.04, 0.25, vol)
            self.assertAlmostEqual(
                p["call"] - p["put"], 7.2 * exp(-0.04 * 0.25) - 7.1 * exp(-0.02 * 0.25), places=10
            )

    def test_expiry(self):
        self.assertEqual(pricing(7, 7.2, 0.02, 0.04, 0, 0.06)["put"], 0.20000000000000018)

    def test_mass(self):
        self.assertAlmostEqual(
            risk([0, 1, 2, 3], 3, 0.625)["target_shortfall_cvar"], (3 + 0.5 * 2) / 1.5
        )

    def test_seed(self):
        self.assertEqual(scenarios(7, 0, 0.06, 1), scenarios(7, 0, 0.06, 1))

    def test_duplicate(self):
        f = dict(
            id="1",
            date="2027-04-01",
            currency="USD",
            amount=10,
            status="confirmed",
            direction="receivable",
        )
        with self.assertRaises(ValueError):
            exposure([f, f])

    def test_delivery(self):
        flows = [
            dict(
                id="a",
                date="2027-04-01",
                currency="USD",
                amount=600000,
                status="confirmed",
                direction="receivable",
            ),
            dict(
                id="b",
                date="2027-04-01",
                currency="USD",
                amount=200000,
                status="confirmed",
                direction="payable",
            ),
        ]
        c = dict(
            type="put",
            state="Active",
            maturity="2027-04-01",
            settlement="physical",
            notional=560000,
        )
        self.assertEqual(monitor(flows, c, True)[0]["amount"], 160000)
        self.assertTrue(monitor(flows, c)[0]["type"].startswith("Conditional"))

    def test_bounds(self):
        o = optimize([6.9, 7.2, 7.5], 800000, 5200000, 7.18, 7.2, 0.06, 0, 0, 500000)
        self.assertEqual(o["best"]["option"], 0)
        self.assertEqual(o["best"]["forward"], 0)
        self.assertEqual(
            optimize([7], 1, 0, 7, 7, 0.1, 0, 0, 0, existing=2)["status"], "overhedged"
        )


if __name__ == "__main__":
    unittest.main()
