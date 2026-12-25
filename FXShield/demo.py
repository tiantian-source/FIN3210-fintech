"""Reproduce the 90-day exporter case with local models and synthetic data."""

from explanation import Explanation
from product import portfolio


def run():
    case = portfolio.example()
    day = case["maturity"]
    print("FXShield | 90-day exporter case | synthetic inputs\n")

    quote = portfolio.analyze("order_price", portfolio.demo("order_price"))
    print(f"1. Minimum invoice r1 under both FX scenarios: USD {quote['minimum_usd']:,.2f}")

    exposure = portfolio.analyze("exposure", case)["dates"][day]
    print(
        f"2. Net receivable: USD {exposure['net']:,.0f} | coverage cap: USD {exposure['qmax']:,.0f}"
    )

    terms = portfolio.analyze("payment_terms", portfolio.demo("payment_terms"))
    original, delayed = terms["plans"]
    print(
        f"3. Present value of receipts: USD {original['pv_usd']:,.2f} on time"
        f" vs USD {delayed['pv_usd']:,.2f} after delay"
    )

    stress = case["fixed"][0]
    scenario = dict(case, fixed=[{day: case["spot"]}, stress])
    base, downside = portfolio.analyze("profit", scenario)["fixed"]
    print(
        f"4. Unhedged profit at {case['spot']:.2f}: CNY {base['profit']:,.0f}"
        f" | at {stress[day]:.2f}: CNY {downside['profit']:,.0f}"
    )

    fixed = portfolio.analyze("optimization", case)
    print(
        f"5. Feasible grid points: {fixed['feasible']}/{fixed['candidates']}"
        f" | forward: USD {fixed['best']['xf']:,.0f} | put: USD {fixed['best']['xp']:,.0f}"
    )
    model = dict(case, n=10_000, mu=0, seed=3210)
    del model["fixed"]
    sim = portfolio.analyze("optimization", model)
    print(
        f"   {model['n']:,} paths | target shortfall CVaR (95%):"
        f" CNY {sim['risk']['cvar95']:,.2f} unhedged vs CNY {sim['best']['cvar95']:,.2f} hedged"
    )

    # This existing physical forward is independent of the grid search.
    late = portfolio.demo("position_monitor")
    on_time = dict(late, flows=case["flows"])

    def gap(inputs):
        return portfolio.analyze("position_monitor", inputs)["mandatory"]["gap"]["USD"]

    before, after = gap(on_time), gap(late)
    print(f"6. Existing forward | USD gap before delay: {before:,.0f} | after: {after:,.0f}")

    # Literal template, no network request. Values come from the preceding calculation.
    renderer = Explanation({"gap": {"value": str(after), "unit": "USD"}}, emit=None)
    renderer.accept("The settlement shortfall is {{gap}}.")
    print("\nOffline template rendering:", renderer.text)


if __name__ == "__main__":
    run()
