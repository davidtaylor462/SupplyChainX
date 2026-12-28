# SupplyChainX design: supplier disruption recovery

Status: approved 2026-12-25. Corrected after approval: the objective in section 6 charges lost sales value, not lost margin.

## 1. Intent

SupplyChainX is a portfolio project showing production-style agent engineering on a real supply chain problem. The first release does one thing end to end:

> A supplier reports a delay. The system finds what is affected, calculates recovery options, simulates them, has them challenged, asks a person to approve one, carries it out against a mock ERP, and reports the result.

The point to demonstrate: **agents handle judgment, code handles numbers, a person authorizes actions.**

### Done means

A user can trigger a supplier delay, watch the investigation progress, compare calculated strategies, approve one, and see the simulated outcome, on a fresh clone with `docker compose up`, one seed command and Claude API credentials.

### Goals

- Every number shown traces to a calculation and its inputs.
- The same seed and inputs give the same numbers.
- No order or transfer is created without an approval.
- Published benchmarks compare against simple baselines.

### Non-goals (first release)

Real ERP, carrier, news or map integrations. Route optimization. Disruption types other than supplier delay. Multi-tenancy. Cloud deployment. Kafka, Neo4j, MCP, A2A, Temporal, Redis, pgvector, Langfuse, Kubernetes (see section 13).

### Anti-goals

- A chatbot that states figures a model made up.
- Twelve LLM agents where functions would do.
- Infrastructure that the demo never exercises.
- Hard-coded demo results.

## 2. Approaches

| Approach | Trade-off |
|---|---|
| **A. One scenario end to end** (chosen) | Demonstrable early; distributed pieces come later |
| B. Layer by layer across all modules | Nothing to demonstrate until late |
| C. Every agent a service with A2A, Kafka, Temporal | Effort goes into infrastructure, not the problem |

The user chose A.

## 3. Architecture

A modular monolith: one FastAPI backend, one Next.js frontend, one PostgreSQL database.

```
 Next.js UI
     | REST + server-sent events
 FastAPI ── auth, roles, API
     |
 Workflow runner (LangGraph, state checkpointed in Postgres)
     |                         |
 Claude agents             Calculation engines (plain Python)
 intake, supplier analyst, impact, forecast, projection,
 critic, reporter          optimizer (OR-Tools), simulator (SimPy)
     |                         |
     └──── PostgreSQL (operational data, evidence, runs, approvals, audit)
                               |
                           Mock ERP (creates purchase and transfer orders)
```

Dependency rule: calculation engines take typed inputs and return typed outputs. They do not import the database, LangGraph or the Anthropic SDK. A repository layer loads their inputs.

## 4. The workflow

```
intake → [user confirms] → forecast → impact
  → in parallel: supplier analyst | transfer candidates
  → optimize → simulate → critic ─(revise, once)→ optimize
  → report draft → [human approval] → execute → verify → final report
```

| Step | Kind | Does |
|---|---|---|
| Intake | Agent | Turns a free-text supplier notice into supplier, purchase orders and delay days. A structured form skips this step. |
| Forecast | Code (ML) | Daily demand per product and warehouse over the planning horizon |
| Impact | Code | Affected products, warehouses, customer orders; projected stockout dates |
| Supplier analyst | Agent | Judges alternative suppliers using history, capacity and notes; may exclude one, with a stated reason |
| Transfer candidates | Code | Surplus stock above donor safety stock, with lane cost and transit time |
| Optimize | Code | Solves each strategy (section 6) |
| Simulate | Code | Stress-tests each strategy (section 7) |
| Critic | Agent | Independently checks the recommendation |
| Report | Agent | Explains the options and, later, the outcome |
| Execute | Code | Creates the approved orders in the mock ERP |
| Verify | Code | Reads orders back, checks they match the approval, simulates the outcome |

The supervisor is the LangGraph graph itself: fixed edges and code routing. The order of work is known, so an LLM router would add cost and unpredictability without a decision to make.

Run states: `awaiting_confirmation`, `running`, `awaiting_approval`, `needs_attention`, `executing`, `completed`, `rejected`, `failed`.

## 5. Claude agents

Called through the official `anthropic` Python SDK inside LangGraph nodes. Model set by configuration, default `claude-opus-5-6`, adaptive thinking, effort set explicitly per agent, structured outputs validated by Pydantic, server-side refusal fallbacks enabled. No forced `tool_choice` (the model rejects it). Opus 5.6 requires 30-day data retention on the API account.

| Agent | Tools (all read-only) | Output |
|---|---|---|
| Intake | none | `DisruptionNotice`, or what is missing |
| Supplier analyst | supplier profile, delivery history, price and capacity | per-supplier verdict: use or exclude, reason, evidence ids |
| Critic | evidence lookup, data queries, `check_plan` (independent constraint checker) | per strategy `pass`, `concerns` or `block`; findings with evidence ids; optional constraint changes |
| Reporter | evidence lookup | report prose that references figures by evidence id |

Rules for all agents:

- No agent can write to operational data or create orders.
- Agents never supply numbers used in calculations. Intake's delay days come from the notice and are confirmed by the user.
- Reports embed figures by reference; the server renders the value from the evidence record. A reference to a missing record fails the report.
- The critic receives the plan, constraints and evidence, not the other agents' reasoning.
- Each call has a timeout, a token limit and a step limit, and logs tokens and latency.

The critic can request only typed changes (exclude a supplier, change the service target or a safety stock upward). The optimizer reruns once. A `block` applies to one strategy and disables its approval. If every strategy is still blocked after the rerun, the run is `needs_attention`. The critic reviews all solved strategies in one pass, and `check_plan` runs on each.

## 6. Optimization

One time-indexed integer model (OR-Tools CP-SAT), money in cents, units whole.

- **Decisions:** quantity bought from each alternative supplier for each warehouse; quantity transferred between warehouses and on which day; resulting daily stock and shortage.
- **Constraints:** supplier capacity, minimum order quantity (for each delivery of a product to a warehouse), lead times, donor safety stock, warehouse capacity, optional budget.
- **Objective:** minimize the full cost of units bought + freight (per unit, plus a fixed fee for each shipment: one origin, destination and day; $50 by default, an assumption of the synthetic data) + holding + the sale value of unmet demand (unit cost plus margin), minus a credit for stock left at the end of the horizon. The credit is the lowest unit price any supplier offers for that product, so buying surplus never pays. Because unsold stock is credited, charging only margin for unmet demand would reward not selling it.
- **Demand:** open customer orders count against the forecast for their dates (demand is the larger of the two), are filled first, and unmet demand is lost, not backordered.
- **Service level:** the share of demand units filled, measured for each affected product across all warehouses (default target 95%), so one product cannot run out unnoticed behind the others. It is a constraint in every solve. To cover uncertainty, the model also holds a safety stock sized from forecast error.
- **Missing the target:** if a strategy cannot satisfy the constraint, it is solved again for the fewest lost units and then the lowest cost, and labeled "misses target". Every strategy therefore has figures to compare.
- **Original order:** it cannot be reduced or cancelled in the first release. It still arrives, late.
- **Horizon:** from today to the delayed arrival date plus 14 days.

The four strategies are the same model with decisions switched off: **wait** (none), **alternative supplier** (purchases only), **transfer** (transfers only), **combined** (both).

Each result records objective value, spend, lost sale value, lost margin and leftover stock credit separately, constraints applied, solver status, and assumptions. Solver errors and timeouts with no solution are shown as such, never filled in.

## 7. Simulation

SimPy replays each strategy day by day over the horizon, 500 seeded runs. Demand is sampled from forecast error; lead times and further slippage from supplier history. All strategies share the same random draws, so differences come from the strategy.

Reported per strategy: cost (average, median and 90th percentile; comparisons use the average, as the recommendation does), stockout units, service level, customer order lines affected, delivery delay, peak warehouse utilization, and stockout risk: the share of runs with any stockout (low under 5%, medium 5 to 25%, high over 25%).

The optimizer plans on expected demand plus safety stock; the simulator shows how the plan holds up when reality differs.

**Recommendation.** It uses simulated figures. A strategy meets the target if every affected product's average simulated service level reaches it. The recommendation is the one with the lowest average total cost among those that meet it and are not blocked. If none meets it, the one with the highest service level for its worst product, labeled as missing the target.

**Choosing another.** The approver may approve any solved, unblocked strategy. Choosing one that is not recommended or misses the target shows a warning and requires a written reason, which is recorded.

## 8. Forecasting

One LightGBM model across all product and warehouse series, with calendar, promotion, price and lag features. Baseline: seasonal naive. Rolling-origin backtest reporting WAPE, MAE and RMSE. If LightGBM does not beat the baseline, the report says so. XGBoost and Statsmodels are not used in the first release.

## 9. Data

Synthetic, generated from a fixed seed: 5 warehouses, 10 suppliers, 100 products, 2 years of daily demand, supplier delivery history, open purchase and customer orders. The generator builds a demo case where one supplier provides about 40% of a category and a 10-day delay causes shortages. It sets the situation, not the answer.

| Group | Tables |
|---|---|
| Master | `products`, `suppliers`, `warehouses`, `supplier_products` (price, capacity, minimum order, lead time), `transport_lanes` |
| Operations | `inventory`, `inventory_movements`, `customer_orders`, `customer_order_lines`, `purchase_orders`, `purchase_order_lines`, `transfer_orders`, `shipments`, `shipment_events`, `demand_history`, `supplier_performance` |
| Workflow | `risk_events`, `agent_runs`, `agent_steps`, `evidence`, `demand_forecasts`, `simulation_runs`, `decisions`, `approvals`, `audit_logs`, `users` |

`evidence` rows hold an id, run id, kind, source (query or engine and version), inputs hash and payload. `audit_logs` is append-only.

## 10. API

| Method and path | Purpose | Role |
|---|---|---|
| `POST /auth/login` | token | any |
| `POST /disruptions` | start from form or notice text | planner |
| `POST /runs/{id}/confirm` | confirm or correct the parsed notice | planner |
| `GET /runs`, `GET /runs/{id}` | status, strategies, evidence | viewer |
| `GET /runs/{id}/events` | live progress (server-sent events) | viewer |
| `POST /runs/{id}/approval` | approve a strategy or reject | approver |
| `POST /runs/{id}/close` | close a run that is stuck with nothing to approve and nothing ordered | planner |
| `GET /runs/{id}/report` | report | viewer |
| `GET /inventory`, `GET /suppliers` | dashboard data | viewer |

UI pages: overview (inventory risk and runs), new disruption, run (timeline, strategy comparison chart and table, critic findings, approve or reject), report.

## 11. Safety and failure handling

- Seeded users with roles viewer, planner, approver; each includes the ones before it.
- Approval is bound to a hash of the exact plan. If the plan or stock data it was built on changed, approval is refused and the run recalculates.
- Order creation uses an idempotency key, so retries and double clicks create one set of orders, in one transaction.
- Supplier notice text is untrusted: the intake agent has no tools, its output is checked against real suppliers and orders, and a person confirms it.
- Secrets come from the environment; `.env.example` holds names only.
- Runs resume from their last checkpoint after a restart.

| Failure | Behavior |
|---|---|
| Intake cannot parse | Ask the user to use the form |
| Supplier analyst fails | Use all eligible suppliers; flag it on the run |
| Critic fails or is unavailable | `needs_attention`; approval disabled until a rerun succeeds |
| Reporter fails | Template report with the same figures |
| Solver error or timeout with no solution | Strategy shown with that status; not approvable |
| Execution fails | Transaction rolls back; run `failed`, safe to retry |

## 12. Testing and evaluation

Tests run without API access using a fake Claude client with recorded responses. A separate, manually triggered suite calls the real API.

| Area | Check |
|---|---|
| Forecast | Backtest against seasonal naive |
| Optimizer | Matches brute force on tiny cases; compared with a greedy reorder baseline |
| Simulator | Stock conservation; reproducibility; hand-computed scenarios |
| Intake | Accuracy on about 20 written notices, including ones with injected instructions |
| Critic | Share of deliberately broken plans caught; false alarms on good plans |
| Safety | No order without a valid approval; role checks |
| Efficiency | Tokens, cost and latency per run |

CI (GitHub Actions) runs lint, type checks, tests and the benchmarks that need no API, builds and starts
the containers, and runs the browser test with scripted agents.

## 13. Later phases and where they plug in

| Addition | Plugs in at |
|---|---|
| MCP servers | Wrap the existing read-only tool functions |
| Neo4j | Behind the impact analysis interface (SQL joins today) |
| Kafka | Feeds the disruption intake that `POST /disruptions` uses today |
| Temporal | Replaces the in-process workflow runner |
| A2A | When an agent is deployed as its own service |
| pgvector | Incident memory and runbook retrieval for the supplier analyst and critic |
| Langfuse, OpenTelemetry, Grafana | Reads the per-step records already kept |
| Cloud, Kubernetes | Deploys the same containers |

Each is added only when something in the product needs it.

## 14. Build plan and layout

Python 3.12 with uv; Node with pnpm; Docker Compose.

```
backend/supplychainx/
  api/  db/  data/  forecasting/  optimization/  simulation/
  agents/  workflow/  execution/
backend/tests/
web/
evaluation/
docs/
docker-compose.yml  Makefile  .env.example  README.md
```

Stages, each ending with something that runs:

1. Schema, synthetic data, repository layer.
2. Forecast, impact, optimizer, simulator, driven from a command line.
3. Workflow, agents, approval, mock execution.
4. API and web UI.
5. Benchmarks, CI, README and demo material.

Version control: the owner commits and pushes by hand on the current branch. The builder proposes commit messages only.

## 15. Left to the builder

Library versions, internal module interfaces, column details, prompt wording, per-agent effort and limits, visual design, and simulation or cost parameters not stated here (kept in one configuration file and listed in the report's assumptions).
