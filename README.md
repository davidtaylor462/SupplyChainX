# SupplyChainX

A supplier tells you a shipment is late. SupplyChainX works out which products will run short, builds
four ways to respond, checks them, and recommends one. A person approves it before anything is ordered.

**All data is synthetic and the ERP is simulated.** This is a portfolio project, not a production system.

## What it does

1. Takes a delay, from a form or from the supplier's notice text (which you confirm).
2. Forecasts demand (LightGBM) and finds the shortages.
3. Builds four plans with OR-Tools CP-SAT: wait, buy from another supplier, move stock, or both.
4. Simulates each plan many times (SimPy).
5. Has agents judge supplier reliability, review the plans and write the report.
6. Waits for an approver, then creates the orders and checks them against what was approved.

Code computes every number, agents judge, and a person authorizes. See
[docs/architecture.md](docs/architecture.md).

## Screenshots

From a live run with Claude on the synthetic demo data (2026-12-28). They were taken before the minimum order
applied to each delivery, so some figures and critic remarks differ from what you will see now.

![A completed run: what is affected, and the steps taken](docs/screenshots/run.png)

The four strategies, compared on simulated figures:

<img src="docs/screenshots/strategies.png" alt="Table comparing the four strategies, with the recommended one highlighted" width="720">

The critic agent's review of each plan:

<img src="docs/screenshots/critic.png" alt="Critic findings for each strategy" width="720">

Nothing is ordered until an approver accepts a plan. This one is from a run with scripted agents:

<img src="docs/screenshots/approve.png" alt="Approval panel listing the orders the chosen plan would create" width="360">

The report written after approval:

<img src="docs/screenshots/report.png" alt="Disruption report" width="720">

## Run it

You need Docker and [uv](https://docs.astral.sh/uv/).

```sh
make env                       # writes .env with random local passwords
docker compose up -d --build
make seed                      # migrate, load synthetic data, train the forecast
```

The API logs an error and restarts until `make seed` has trained the model. That is expected.

Open <http://localhost:3020> and sign in as `viewer`, `planner` or `approver`. The passwords are the
`SCX_SEED_*_PASSWORD` values in `.env`. Set `SCX_DB_PORT`, `SCX_API_PORT` or `SCX_WEB_PORT` if a port
is taken.

The demo: report a 10-day delay from `SUP-01` on `PO-0001` and `PO-0002`, compare the strategies, and
approve one. `make seed` again resets the data.

### Scripted or real agents

The containers start in **fake mode**: the agents' answers are scripted, and the UI says so on every
page. No key is needed and nothing is billed.

Fake mode is also the default without containers. To use Claude, put `SCX_LLM_MODE=live` and `ANTHROPIC_API_KEY=...` in `.env`, then
`docker compose up -d`. Every run then costs money. The model is `claude-opus-5-6` unless `SCX_MODEL`
says otherwise.

**The live path has been run twice** (2026-12-26 and 2026-12-28): the demo disruption from notice to
verified orders, about $0.50 in tokens each. The automated tests use scripted responses, and two runs
are not a measure of how well the agents perform.

## Develop without containers

You also need Python 3.12, Node 24 and pnpm. On macOS, LightGBM needs `brew install libomp`.

```sh
make db          # Postgres only, on 127.0.0.1:5442
make seed-local
make api         # http://127.0.0.1:8020  (scripted agents unless SCX_LLM_MODE=live)
make web         # http://127.0.0.1:3020  (run `pnpm install` in web/ once)
```

For live mode without containers, export `ANTHROPIC_API_KEY` in the shell that runs `make api`.

## Tests

```sh
make test lint                              # backend
make test-web                               # component tests, types, build
cd web && pnpm exec playwright test         # browser test, on its own database
cd backend && uv run pytest -m live         # calls the Claude API and costs money
```

## Measured results

From `make bench` on the seeded dataset (2026-12-25, one laptop). They describe synthetic data only.

**Forecast**, three 28-day backtest folds:

| Model | WAPE | MAE | RMSE |
|---|---|---|---|
| LightGBM | 0.2717 | 2.593 | 3.442 |
| Seasonal naive | 0.3720 | 3.551 | 4.691 |

**Demo disruption**, 500 simulated runs per plan (2026-12-28). Each shipment (one origin, destination and
day) costs $50, an assumption of the synthetic data. A supplier's minimum order applies to each delivery of a
product to a warehouse. Net cost credits the stock left at the end, so it can
be negative; lower is better.

| Plan | Mean net cost | Mean units lost | Worst service |
|---|---|---|---|
| Greedy reorder (cheapest supplier for each shortage) | -$91,604 | 323 | 96.5% |
| Optimizer, alternative supplier only | -$91,735 | 408 | 95.1% |
| Optimizer, combined with transfers | -$102,983 | 325 | 96.8% |

Read this plainly: restricted to suppliers, the optimizer costs about the same as the simple greedy rule and
loses more units. With transfers it costs much less, and loses about as many units as the greedy rule. Its
gain comes from moving stock between warehouses.

The fixed shipment fee makes the transfer and combined plans harder to solve. They stop at the solver's
time limit, within 0.5% of the best possible on this scenario, and say so in their assumptions.

`make bench` writes `evaluation/reports/latest.md`. `--live` adds intake accuracy on 20 notices (five
with injected instructions), the critic's catch and false alarm rates, and tokens per run.

## Limits

- One scenario: a supplier delay.
- "Stockout risk" counts any stockout in a run, so on the demo every strategy reads "high".
- The API runs jobs in threads inside one process. It is not built to run as several copies.
- Sign-in has no rate limit, and the stack is meant for localhost.
