# FXShield · FX risk for exporters

**FIN3210 · Group 24 · The Chinese University of Hong Kong, Shenzhen**

What happens if a **$400,000 receipt arrives 30 days late**? An exporter with $800,000 in net receivables can still run short of dollars on settlement day. This example follows the same invoices through pricing, profit scenarios, hedge selection and delivery.

This repository contains a runnable Python selection from our FXShield course demo. The screenshots show the full application running offline. The web interface, enterprise database and cloud client are outside this selection.

## Run locally

Use Python 3.11 or later from the repository root. Only the standard library is required.

```bash
python3 demo.py
python3 -m unittest discover -s tests -v
```

On Windows, use `py -3` in place of `python3`. The demo reads [synthetic inputs](examples/CQO_V13.json) and prints the results without writing to a database or calling an AI service.

## A 90-day export contract

Two customers owe $600,000 and $400,000. A supplier payment of $200,000 falls on the same day. Operating costs total ¥5,200,000. Rates below are CNY per USD.

| Business question | Result from the example |
| --- | ---: |
| How large must the first invoice be to meet the ¥500,000 target at both 6.90 and 7.30? | $626,086.96 |
| How much remains after the supplier payment? | $800,000 |
| How does the delay change the present value of gross receipts at 5% annual funding cost? | $988,041.63 → $986,459.92 |
| What happens to unhedged profit when the exchange rate falls from 7.20 to 6.90? | ¥560,000 → ¥320,000 |

### Choosing a hedge under a payment delay

A 70% coverage cap allows up to $560,000 of new hedges. The search tests 231 forward and put combinations at $28,000 increments. Of these, 120 meet the constraints across the funding scenarios. The highest-ranked feasible combination uses a $392,000 forward and no puts.

![FXShield compares feasible hedges at two exchange rates](screenshots/hedging.png)

### Measuring the trade-off

The second run uses 10,000 shared geometric Brownian motion paths with 6% annual volatility, zero drift and seed 3210. CVaR here measures the average shortfall against the ¥500,000 profit target in the worst 5% of outcomes.

| Simulated metric | Unhedged | Selected hedge |
| --- | ---: | ---: |
| Mean profit | ¥559,693.39 | ¥552,003.63 |
| Target shortfall CVaR (95%) | ¥288,968.02 | ¥125,813.69 |

The hedge reduces downside risk at the cost of some expected profit in this simulation.

![Simulated profit and target shortfall in the full application](screenshots/simulation.png)

### Checking an existing commitment

In a **separate monitoring scenario**, the exporter has already committed to deliver $560,000 under a physical forward. When the second receipt slips by 30 days, only $600,000 − $200,000 = $400,000 is available. With no other USD balance, the delivery gap rises from zero to **$160,000**.

![Settlement monitor showing a 160,000 USD delivery gap](screenshots/settlement.png)

## Explore the code

| File | What to look for |
| --- | --- |
| [demo.py](demo.py) | A short walkthrough of the six business tasks |
| [product/portfolio.py](product/portfolio.py) | Dated cash flows, two-currency funding checks, hedge ranking and settlement alerts |
| [quant_engine](quant_engine/__init__.py) and [engine.py](engine.py) | Pricing, simulation, tail risk and reference calculations |
| [explanation.py](explanation.py) | The Qwen integration’s local rendering step. It substitutes known metric references and rejects unknown references or literal digits in generated text. The demo uses a fixed template to exercise this step offline. |
| [tests](tests/) | 21 financial tests from the project and three offline renderer tests |

The extraction adapts the fixture path, omits database adapters and the optional production-vector hook, and formats the Python source for readability. The example uses synthetic prices, fixed assumptions and a finite grid. It provides no executable quotes or trading service.
