# Supplier Disruption Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A user reports a supplier delay, watches it investigated, compares calculated recovery strategies, approves one, and sees the simulated outcome.

**Architecture:** Modular monolith. Pure calculation engines (forecast, impact, optimizer, simulator) take and return Pydantic types; four Claude agents handle judgment; a LangGraph graph checkpointed in Postgres runs the workflow; FastAPI and Next.js expose it.

**Tech Stack:** Python 3.12, uv, FastAPI, Pydantic 2, SQLAlchemy 2, Alembic, PostgreSQL 16, LangGraph, `anthropic`, OR-Tools CP-SAT, SimPy, LightGBM, NumPy/Pandas, pytest, ruff, mypy; Next.js, TypeScript, Tailwind, Recharts, pnpm, Vitest, Playwright; Docker Compose.

**Spec:** [2026-12-25-supplychainx-design.md](../specs/2026-12-25-supplychainx-design.md)

## Global Constraints

- **Git: never run `git commit`, `git push`, `git checkout -b`, `git switch`, `git branch` or `git worktree`.** Stay on `main`. Each task ends by giving the owner a commit message. This overrides any skill that says otherwise.
- Money is `int` cents. Stock and order quantities are `int` units. A "day" is an `int` offset from `as_of`; day 0 is today. Within a day, arrivals happen before demand.
- IDs are strings: `SKU-001`, `SUP-01`, `WH-1`, `PO-0001`.
- The data's `as_of` is fixed at `2026-01-05`. No engine reads the system clock or unseeded randomness.
- Engines (`forecasting/`, `analysis/`, `optimization/`, `simulation/`) import no database, LangGraph or Anthropic code.
- Model `claude-opus-5-6` (setting `SCX_MODEL`). Every request: `thinking={"type": "adaptive"}`, explicit `output_config.effort`, `betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`. Never `tool_choice` `any` or `tool`. No `temperature`, `top_p`, `top_k`.
- Version floors: `anthropic>=1.14`, `langgraph>=1.3`, `langgraph-checkpoint-postgres>=3.3`, `ortools>=9.15`, `simpy>=4.1`, `lightgbm>=4.7`, `fastapi>=0.168`. Commit-ready lock files (`uv.lock`, `pnpm-lock.yaml`).
- On macOS LightGBM needs `brew install libomp`; say so in the README.
- Defaults: service target `0.95` per affected product; 500 simulation runs; horizon = delayed arrival day + 14; risk low `< 0.05`, medium `<= 0.25`, else high.
- Secrets only from the environment; `.env.example` holds names only.
- Tests run without network or API access. Live-API tests are marked `live` and excluded by default.
- All commands run from `backend/` unless stated.

## Review Focus

1. A notice naming an unknown supplier or order, or an order already received: the user is asked to correct it and no run proceeds (Tasks 8, 10, 14).
2. Delay of 0, a negative number, or over 180 days: rejected with a message (Task 14).
3. A delay that causes no shortage: `wait` is recommended and approving it creates no orders (Tasks 7, 12).
4. An affected product with no alternative supplier and no surplus anywhere: every strategy shows "misses target" with figures, nothing crashes (Task 6).
5. Stock or orders change between recommendation and approval (for example another run used the surplus): approval is refused as stale (Task 12).

## File Structure

```
backend/
  pyproject.toml  alembic.ini  migrations/
  supplychainx/
    config.py          settings
    domain.py          shared Pydantic types
    db/                models.py, session.py, repository.py
    data/generate.py   seeded synthetic data
    forecasting/       features.py, model.py, backtest.py
    analysis/          impact.py, transfers.py
    optimization/      model.py, check.py
    simulation/        simulator.py, recommend.py
    evidence.py
    agents/            runtime.py, fake.py, tools.py, intake.py, supplier_analyst.py, critic.py, reporter.py
    workflow/          state.py, graph.py, runner.py
    execution/erp.py
    api/               main.py, auth.py, routes/
    cli.py
  tests/               mirrors the package; conftest.py, factories.py
web/  evaluation/  docker-compose.yml  Makefile  .env.example  README.md
```

`analysis/`, `domain.py` and `evidence.py` are additions to the spec's layout.

Every task follows: write the tests shown, run them and see them fail, implement, run them and see them pass, then hand the owner the commit message.

---

### Task 1: Scaffold and domain types

**Files:** Create `backend/pyproject.toml`, `supplychainx/config.py`, `supplychainx/domain.py`, `tests/test_domain.py`, `docker-compose.yml` (Postgres only), `Makefile`, `.env.example`, `.gitignore`.

**Interfaces — Produces** (all in `domain.py`, Pydantic, `extra="forbid"`):

```python
class Strategy(StrEnum): WAIT="wait"; ALTERNATIVE="alternative_supplier"; TRANSFER="transfer"; COMBINED="combined"
class SolveStatus(StrEnum): OPTIMAL="optimal"; FEASIBLE="feasible"; TIMEOUT="timeout"; ERROR="error"
Product(id, category: str, unit_price_cents, unit_margin_cents)
Warehouse(id, name: str, capacity_units)
SupplierOffer(supplier_id, product_id, unit_price_cents, capacity_units, min_order_qty, lead_time_days)
Lane(origin_id, dest_warehouse_id, cost_cents_per_unit, transit_days)   # origin: warehouse or supplier
Stock(product_id, warehouse_id, qty)
OpenPOLine(po_id, supplier_id, product_id, warehouse_id, qty, due_day)
DemandSeries(product_id, warehouse_id, mean: list[float], error_std: float)  # len(mean) == horizon_days
BookedLine(order_line_id: str, product_id, warehouse_id, day, qty)
Disruption(supplier_id, po_ids: list[str], delay_days)
PlanningInput(as_of: date, horizon_days, products: list[Product], warehouses: list[Warehouse],
    offers: list[SupplierOffer], lanes: list[Lane], on_hand: list[Stock], open_pos: list[OpenPOLine],
    demand: list[DemandSeries], booked: list[BookedLine], safety_stock: list[Stock],
    service_target: float = 0.95, budget_cents: int | None = None, excluded_supplier_ids: list[str] = [])
    # open_pos already carry the delayed due_day; delayed offers from the disrupted supplier are not alternatives
Purchase(supplier_id, product_id, warehouse_id, qty, arrival_day)
Transfer(product_id, from_warehouse_id, to_warehouse_id, qty, dispatch_day, arrival_day)
Plan(strategy, status: SolveStatus, purchases: list[Purchase], transfers: list[Transfer], meets_target: bool,
    objective_cents, spend_cents, holding_cents, lost_sales_cents, lost_margin_cents, leftover_credit_cents,
    total_cost_cents, lost_units, constraints: list[str], assumptions: list[str])
CostConfig(holding_cents_per_unit_day=1, safety_z=1.65, safety_penalty_cents_per_unit_day=10, time_limit_s=30.0)
def daily_demand(inp: PlanningInput, product_id: str, warehouse_id: str) -> list[int]
    # per day: max(round(mean[d]), sum of booked qty that day)
```

`config.py`: `Settings` (pydantic-settings, prefix `SCX_`): `database_url`, `model="claude-opus-5-6"`, `llm_mode: Literal["live","fake"]="live"`, `jwt_secret`, `sim_runs=500`, `seed=42`.

- [ ] **Step 1: Test**

```python
def test_booked_orders_raise_demand_but_do_not_add_to_forecast():
    inp = make_input(mean=[10, 10], booked=[("WH-1", 0, 4), ("WH-1", 1, 25)])
    assert daily_demand(inp, "P1", "WH-1") == [10, 25]

def test_demand_series_must_match_horizon():
    with pytest.raises(ValidationError):
        make_input(horizon_days=3, mean=[10, 10])
```

`make_input` lives in `tests/factories.py`.

- [ ] **Step 2: Run** `uv run pytest tests/test_domain.py` — FAIL (import error).
- [ ] **Step 3: Implement**; configure ruff, mypy strict, pytest (`-m "not live"` by default). `make db` runs `docker compose up -d postgres`.
- [ ] **Step 4: Run** `uv run pytest && uv run ruff check . && uv run mypy supplychainx` — PASS.
- [ ] **Step 5: Commit message:** `chore: scaffold backend and domain types`

### Task 2: Database schema

**Files:** Create `supplychainx/db/{models,session}.py`, `alembic.ini`, `migrations/`, `tests/db/test_schema.py`.

**Interfaces — Produces:** SQLAlchemy models for every table in spec section 9, class names in PascalCase singular (`PurchaseOrderLine` for `purchase_order_lines`); `session_scope() -> ContextManager[Session]`. Required constraints: `inventory` unique `(product_id, warehouse_id)` and `qty >= 0`; `approvals.idempotency_key` unique; `audit_logs` rejects UPDATE and DELETE (trigger); `agent_runs.state` uses the spec's run states; `agent_steps(run_id, seq, name, status, detail JSON, input_tokens, output_tokens, latency_ms)`.

- [ ] **Step 1: Tests** (use a `_test` database created by `conftest.py` with `alembic upgrade head`):

```python
def test_migration_creates_all_spec_tables(engine):
    assert SPEC_TABLES <= set(inspect(engine).get_table_names())

def test_audit_log_is_append_only(session):
    row = add_audit(session)
    with pytest.raises(DBAPIError):
        session.execute(delete(AuditLog).where(AuditLog.id == row.id))
```

- [ ] **Step 2: Run** `make db && uv run pytest tests/db` — FAIL.
- [ ] **Step 3: Implement** models and the initial migration.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit message:** `feat: add database schema and migrations`

### Task 3: Synthetic data

**Files:** Create `supplychainx/data/generate.py`, `supplychainx/cli.py` (`seed`), `tests/data/test_generate.py`.

**Interfaces — Produces:** `generate(seed: int = 42) -> Dataset` (plain dataclass of row lists, one attribute per seeded table); `load(dataset, session) -> None` (truncates, then inserts); `AS_OF = date(2026, 1, 5)`; `DEMO = Disruption(supplier_id="SUP-01", po_ids=[...], delay_days=10)`.

- [ ] **Step 1: Tests**

```python
def test_shape(ds):
    assert (len(ds.warehouses), len(ds.suppliers), len(ds.products)) == (5, 10, 100)
    assert history_days(ds) == 730

def test_same_seed_same_data():
    assert generate(7) == generate(7)

def test_demo_supplier_supplies_about_40_percent_of_one_category(ds):
    assert 0.35 <= category_share(ds, "SUP-01") <= 0.45

def test_demo_delay_causes_shortage_and_leaves_options(ds):
    affected = products_short_under_delay(ds, DEMO)   # naive projection with historic mean demand
    assert affected
    assert any(has_alternative_offer(ds, p, "SUP-01") for p in affected)
    assert any(has_surplus_warehouse(ds, p) for p in affected)
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** with one `np.random.default_rng(seed)`: weekly and yearly seasonality, promotions, supplier delivery slips, open POs and booked orders. Shape the situation only; write no expected answers.
- [ ] **Step 4: Run** tests, then `uv run scx seed` — PASS, prints row counts.
- [ ] **Step 5: Commit message:** `feat: generate seeded synthetic supply chain data`

### Task 4: Demand forecasting

**Files:** Create `supplychainx/forecasting/{features,model,backtest}.py`, `tests/forecasting/test_model.py`; add `scx train`, `scx backtest`.

**Interfaces — Produces:**
- `build_features(history: pd.DataFrame) -> pd.DataFrame` (history columns `date, product_id, warehouse_id, qty, price_cents, promo`)
- `train(history, seed: int) -> ForecastModel`; `ForecastModel.save(path)`, `.load(path)`
- `ForecastModel.forecast(history, horizon_days: int) -> list[DemandSeries]` (`error_std` from holdout residuals, per series)
- `seasonal_naive(history, horizon_days) -> list[DemandSeries]`
- `backtest(history, folds: int = 3, horizon_days: int = 28) -> BacktestReport(model: Metrics, baseline: Metrics, model_beats_baseline: bool)`; `Metrics(wape, mae, rmse)`

- [ ] **Step 1: Tests**

```python
def test_features_use_only_past_values(history):
    feats = build_features(history)
    changed = history.copy(); changed.loc[changed.date == history.date.max(), "qty"] = 9999
    pd.testing.assert_frame_equal(lag_cols(build_features(changed)), lag_cols(feats))

def test_forecast_is_non_negative_and_covers_horizon(model, history):
    series = model.forecast(history, 24)
    assert all(len(s.mean) == 24 and min(s.mean) >= 0 for s in series)

def test_metrics_hand_computed():
    assert metrics([10, 20], [12, 16]) == Metrics(wape=0.2, mae=3.0, rmse=pytest.approx(10 ** 0.5))

def test_sparse_series_gets_zero_not_nan(history_with_all_zero_series): ...  # mean == [0]*h, error_std == 0
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** one LightGBM model over all series, recursive multi-step, `deterministic=True`, fixed seed.
- [ ] **Step 4: Run** tests and `uv run scx backtest` — PASS; report prints both rows and says if the baseline wins.
- [ ] **Step 5: Commit message:** `feat: add demand forecasting with seasonal naive baseline`

### Task 5: Impact projection and transfer candidates

**Files:** Create `supplychainx/analysis/{impact,transfers}.py`, `tests/analysis/test_impact.py`; extend `tests/factories.py`.

**Interfaces — Produces:**
- `project(inp) -> ImpactResult(items: list[ImpactItem(product_id, warehouse_id, stockout_day: int | None, short_units)], affected_product_ids: list[str], affected_order_line_ids: list[str])`
- `transfer_candidates(inp, product_ids) -> list[Candidate(product_id, from_warehouse_id, to_warehouse_id, max_qty, cost_cents_per_unit, transit_days)]`
- `safety_stock(demand: list[DemandSeries], z: float) -> list[Stock]` = `ceil(z * error_std)`
- `tests/factories.py::tiny_input()`: as_of `AS_OF`, horizon 10; `P1` price 1000 margin 500; `WH-1`, `WH-2` capacity 1000; on hand 20 and 100; mean demand 10/day and 2/day, `error_std` 0; delayed PO 100 units from `SUP-1` to `WH-1`, `due_day` 8; offer `SUP-2` price 1200, capacity 200, minimum 10, lead 3; lanes `WH-2→WH-1` 50 cents, 1 day, and `SUP-2→WH-1`, `SUP-2→WH-2` 100 cents.

- [ ] **Step 1: Tests**

```python
def test_tiny_stockout():
    r = project(tiny_input())
    item = next(i for i in r.items if i.warehouse_id == "WH-1")
    assert (item.stockout_day, item.short_units) == (2, 60)
    assert r.affected_product_ids == ["P1"]

def test_donor_keeps_own_demand_and_safety_stock():
    c, = transfer_candidates(tiny_input(), ["P1"])
    assert (c.from_warehouse_id, c.to_warehouse_id, c.max_qty) == ("WH-2", "WH-1", 80)
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** day-by-day projection with lost sales; surplus = on hand minus horizon demand minus safety stock, floored at 0.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit message:** `feat: add impact projection and transfer candidates`

### Task 6: Optimizer and independent checker

**Files:** Create `supplychainx/optimization/{model,check}.py`, `tests/optimization/{test_model,test_check,test_bruteforce}.py`.

**Interfaces — Produces:**
- `solve(inp: PlanningInput, strategy: Strategy, cfg: CostConfig) -> Plan`
- `check_plan(inp: PlanningInput, plan: Plan) -> list[Violation(code: str, message: str)]` — replays the plan itself and shares no code with `model.py` beyond `domain.py`

Model, over affected products only, one CP-SAT model:
- Variables: `buy[s,p,w]` (placed day 0, arrives at `lead_time_days`), `move[p,a,b,d]`, `inv[p,w,d]`, `short[p,w,d]`.
- `inv[d] = inv[d-1] + arrivals - outbound - (demand - short)`; `short > 0` implies `inv == 0` (stock is never withheld from demand); a warehouse dispatching on day `d` ends that day at or above its safety stock.
- Supplier capacity per offer; `buy` is 0 or at least `min_order_qty`; warehouse total units within capacity; optional budget on spend.
- Objective: `spend + holding + lost_sales - leftover_credit + safety penalty`. `spend` = purchases + freight. `lost_sales` = short × (price + margin). `leftover_credit` = ending stock × the lowest unit price for the product across `Product.unit_price_cents` and offers. `total_cost_cents` = objective without the safety penalty.
- Service: per product, `sum(short) <= floor((1 - target) * sum(demand))`. If infeasible, solve again minimizing `sum(short)`, fix it, minimize cost, set `meets_target=False`.
- Strategy switches: WAIT fixes `buy` and `move` to 0; ALTERNATIVE fixes `move`; TRANSFER fixes `buy`; COMBINED fixes neither.
- One search worker and fixed seed, so results repeat.

- [ ] **Step 1: Tests**

```python
CFG = CostConfig()
def test_wait_loses_sixty_units():
    p = solve(tiny_input(), Strategy.WAIT, CFG)
    assert (p.lost_units, p.meets_target, p.spend_cents) == (60, False, 0)
    assert (p.lost_sales_cents, p.lost_margin_cents) == (90_000, 30_000)

def test_transfer_covers_shortage():
    p = solve(tiny_input(), Strategy.TRANSFER, CFG)
    assert p.meets_target and p.lost_units == 0 and sum(t.qty for t in p.transfers) == 60

def test_alternative_cannot_cover_day_before_lead_time():
    p = solve(tiny_input(), Strategy.ALTERNATIVE, CFG)
    assert (p.lost_units, p.meets_target, sum(x.qty for x in p.purchases)) == (10, False, 50)

def test_combined_prefers_cheaper_transfer():
    p = solve(tiny_input(), Strategy.COMBINED, CFG)
    assert p.purchases == [] and sum(t.qty for t in p.transfers) == 60

def test_minimum_order_capacity_budget_and_exclusion_are_respected(): ...
    # moq=80 -> buys 0 or >=80; capacity=20 -> buys 20; budget=0 -> spend 0; excluded SUP-2 -> no purchases

def test_no_options_still_returns_figures():
    inp = tiny_input(offers=[], on_hand={"WH-1": 20, "WH-2": 20})
    for s in Strategy:
        p = solve(inp, s, CFG)
        assert p.status is SolveStatus.OPTIMAL and not p.meets_target and p.lost_units > 0

def test_checker_accepts_solver_plans_and_catches_tampering():
    inp = tiny_input(); p = solve(inp, Strategy.TRANSFER, CFG)
    assert check_plan(inp, p) == []
    bad = p.model_copy(update={"transfers": [p.transfers[0].model_copy(update={"qty": 500})]})
    assert {v.code for v in check_plan(inp, bad)} >= {"donor_stock"}
```

`test_bruteforce.py`: a 1-product, 4-day instance with one offer and one lane; enumerate every buy and transfer quantity with its own cost function and assert the minimum equals `solve(...).objective_cents`.

- [ ] **Step 2: Run** `uv run pytest tests/optimization` — FAIL.
- [ ] **Step 3: Implement.** A timeout with a solution is `FEASIBLE`; without one, `TIMEOUT` with empty actions.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit message:** `feat: add recovery optimizer and independent plan checker`

### Task 7: Simulator and recommendation

**Files:** Create `supplychainx/simulation/{simulator,recommend}.py`, `tests/simulation/{test_simulator,test_recommend}.py`.

**Interfaces — Produces:**
- `simulate(inp, plan, lead_slips: dict[str, list[int]], cfg: SimConfig(runs=500, seed=42, costs: CostConfig)) -> SimResult(strategy, cost_mean_cents, cost_p50_cents, cost_p90_cents, lost_units_mean, service_by_product: dict[str, float], order_lines_affected_mean, delay_days_mean, peak_utilization, stockout_probability, risk: Literal["low","medium","high"])`
- `recommend(plans: list[Plan], sims: list[SimResult], target: float, blocked: set[Strategy] = set()) -> Recommendation(strategy: Strategy | None, meets_target: bool)`

SimPy processes for arrivals, transfers and daily demand. Demand draw: normal(mean, error_std), rounded, floored at booked quantity. Slip draw: from `lead_slips[supplier_id]` (empty means 0). Each draw's generator is keyed `(seed, run, kind, series-or-order)` so strategies share draws. A transfer ships only what is in stock at dispatch.

- [ ] **Step 1: Tests**

```python
def test_without_noise_matches_optimizer():
    inp = tiny_input(); p = solve(inp, Strategy.WAIT, CostConfig())
    r = simulate(inp, p, {}, SimConfig(runs=5))
    assert (r.lost_units_mean, r.stockout_probability, r.risk) == (60, 1.0, "high")
    assert r.cost_p50_cents == p.total_cost_cents

def test_reproducible_and_shared_draws(): ...
    # same seed -> equal results; a plan with no actions under two strategy labels -> identical metrics

def test_product_with_zero_demand_has_full_service(): ...   # service_by_product["P1"] == 1.0

@pytest.mark.parametrize("prob,risk", [(0.049,"low"), (0.05,"medium"), (0.25,"medium"), (0.251,"high")])
def test_risk_bands(prob, risk): assert risk_band(prob) == risk

def test_recommends_cheapest_that_meets_target(): ...
def test_blocked_strategy_is_skipped(): ...
def test_none_meets_target_picks_best_worst_product(): ...  # meets_target is False

def test_no_shortage_recommends_wait():
    inp = tiny_input(on_hand={"WH-1": 200, "WH-2": 100})
    plans = [solve(inp, s, CostConfig()) for s in Strategy]
    sims = [simulate(inp, p, {}, SimConfig(runs=5)) for p in plans]
    assert recommend(plans, sims, 0.95).strategy is Strategy.WAIT
```

Qualifying means every `service_by_product` value `>= target`; cheapest is lowest `cost_mean_cents`; ties go in the order wait, transfer, alternative, combined. Plans without a solution are never recommended.

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement. Step 4: Run** — PASS.
- [ ] **Step 5: Commit message:** `feat: add simulation and strategy recommendation`

### Task 8: Repository, evidence and command-line run

**Files:** Create `supplychainx/db/repository.py`, `supplychainx/evidence.py`, `tests/db/test_repository.py`, `tests/test_cli.py`; add `scx analyze`.

**Interfaces — Produces:**
- `load_history(session) -> pd.DataFrame`; `load_lead_slips(session) -> dict[str, list[int]]`
- `load_planning_input(session, disruption: Disruption, model: ForecastModel, excluded: list[str] = [], target: float = 0.95) -> PlanningInput` — applies the delay; on hand is net of open transfer orders; open POs include recovery POs; raises `UnknownReference(field, value)` or `OrderNotOpen(po_id)`
- `EvidenceStore` protocol: `add(run_id, kind: str, source: str, inputs: BaseModel | dict, payload: BaseModel | dict) -> str`, `get(evidence_id) -> Evidence`, `list(run_id) -> list[Evidence]`; `MemoryEvidenceStore`, `DbEvidenceStore`

- [ ] **Step 1: Tests**

```python
def test_delay_moves_only_named_orders(seeded):
    before = due_days(seeded); inp = load_planning_input(seeded, DEMO, model)
    assert all(l.due_day == before[l.po_id] + 10 for l in inp.open_pos if l.po_id in DEMO.po_ids)
    assert inp.horizon_days == max(before[p] for p in DEMO.po_ids) + 10 + 14

@pytest.mark.parametrize("d,err", [(unknown_supplier, UnknownReference), (received_po, OrderNotOpen),
                                   (other_suppliers_po, UnknownReference)])
def test_bad_references_are_rejected(seeded, d, err): ...

def test_evidence_round_trip_keeps_inputs_hash(): ...

def test_cli_analyze_prints_four_strategies(seeded, capsys): ...
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** `scx analyze` chains forecast, impact, `solve` for each strategy, `check_plan`, `simulate`, `recommend`.
- [ ] **Step 4: Run** tests and `uv run scx analyze --demo` — PASS; every solver plan has no violations and the run finishes in under 2 minutes. If slower, restrict transfer dispatch days and record it in `assumptions`.
- [ ] **Step 5: Commit message:** `feat: load planning inputs, record evidence, run analysis from CLI`

### Task 9: Agent runtime

**Files:** Create `supplychainx/agents/{runtime,fake}.py`, `tests/agents/test_runtime.py`, `tests/agents/test_live.py` (marked `live`).

**Interfaces — Produces:**

```python
class LLMClient(Protocol):
    def create(self, **kwargs: Any) -> BetaMessage: ...
@dataclass(frozen=True)
class AgentSpec(Generic[T]):
    name: str; system: str; output_model: type[T]; tools: tuple[BetaFunctionTool, ...] = ()
    effort: str = "medium"; max_tokens: int = 16000; max_steps: int = 8; timeout_s: float = 120.0
StepRecord(name, status, input_tokens, output_tokens, latency_ms, detail: dict)
class AgentError(Exception): reason: Literal["refusal","max_tokens","schema","step_limit","api","timeout","invalid_output"]
def run_agent(client: LLMClient, spec: AgentSpec[T], content: str, record: Callable[[StepRecord], None], model: str) -> T
class AnthropicClient(LLMClient)          # wraps client.beta.messages.create
class FakeClient(LLMClient)               # scripted responses; records requests
```

A manual loop: pass `beta_tool` functions as `tools`; set `output_config={"effort": ..., "format": {"type": "json_schema", "schema": ...}}` from `output_model.model_json_schema()`. Append `response.content` unchanged before tool results, all results in one user message, errors as `is_error`. Run tools only when `stop_reason == "tool_use"`; continue on `pause_turn`; parse only on `end_turn`. Retry once on `schema_enforcement_failed`. Output models have no numeric or length constraints (unsupported schema keywords are rejected); validate ranges in code.

- [ ] **Step 1: Tests**

```python
def test_runs_tool_then_parses(): ...        # fake: tool_use then end_turn; result sent back; returns model
def test_request_settings():
    req = fake.requests[0]
    assert req["model"] == "claude-opus-5-6" and req["fallbacks"] == "default"
    assert req["thinking"] == {"type": "adaptive"} and req["output_config"]["effort"] == "medium"
    assert "tool_choice" not in req and "temperature" not in req

@pytest.mark.parametrize("stop,reason", [("refusal","refusal"), ("max_tokens","max_tokens")])
def test_bad_stops_raise_and_run_no_tools(stop, reason): ...
def test_step_limit(): ...
def test_tool_exception_is_returned_as_error_result(): ...
```

`test_live.py`: one real structured call with one tool.

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement. Step 4: Run** `uv run pytest tests/agents` — PASS. Ask the owner before running `-m live` (it costs money).
- [ ] **Step 5: Commit message:** `feat: add Claude agent runtime with fake client`

### Task 10: Intake and supplier analyst

**Files:** Create `supplychainx/agents/{tools,intake,supplier_analyst}.py`, `tests/agents/{test_intake,test_supplier_analyst}.py`.

**Interfaces — Produces:**
- `IntakeResult(supplier_id: str | None, po_ids: list[str], delay_days: int | None, missing: list[str])`; `run_intake(client, notice: str, known: SupplierDirectory, record, model) -> IntakeResult` — no tools
- `SupplierAssessment(verdicts: list[SupplierVerdict(supplier_id, decision: Literal["use","exclude"], reason: str, evidence_ids: list[str])])`; `run_supplier_analyst(client, tools: ReadTools, supplier_ids, record, model) -> SupplierAssessment`
- `ReadTools(session, evidence: EvidenceStore, run_id)` with `beta_tool` factories `supplier_profile`, `delivery_history`, `price_and_capacity`, `evidence_lookup`, `query_inventory`; each query result is stored as evidence and returns its id. All read-only (`SET TRANSACTION READ ONLY`).

The notice is passed inside a delimited block with the instruction that it is data to extract from. Code, not the agent, then validates: unknown supplier or PO ids are moved to `missing`; `delay_days` outside 1..180 is moved to `missing`.

- [ ] **Step 1: Tests**

```python
def test_unknown_ids_become_missing(): ...   # fake returns "SUP-99" -> supplier_id None, "supplier_id" in missing
def test_delay_out_of_range_becomes_missing(): ...   # 0, -3, 400
def test_intake_request_has_no_tools(): ...
def test_verdict_for_unrequested_supplier_is_dropped(): ...
def test_missing_verdict_defaults_to_use_and_is_flagged(): ...
def test_read_tools_cannot_write(seeded): ...
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement. Step 4: Run** — PASS.
- [ ] **Step 5: Commit message:** `feat: add intake and supplier analyst agents`

### Task 11: Critic and reporter

**Files:** Create `supplychainx/agents/{critic,reporter}.py`, `tests/agents/{test_critic,test_reporter}.py`.

**Interfaces — Produces:**
- `CriticReport(reviews: list[StrategyReview(strategy, verdict: Literal["pass","concerns","block"], findings: list[Finding(text, evidence_ids)])], changes: list[Change(kind: Literal["exclude_supplier","raise_service_target","raise_safety_stock"], supplier_id: str | None, value: float | None)])`
- `run_critic(client, tools, bundle: CriticBundle(inp_summary, plans, sims, violations), record, model) -> CriticReport`; tools add `check_plan_tool`
- `apply_changes(inp: PlanningInput, changes) -> PlanningInput` — ignores lowering changes
- `ReportDraft(sections: list[Section(title, body)])`; `run_reporter(client, tools, run_summary, record, model) -> ReportDraft`
- `render(draft, evidence: EvidenceStore) -> str` — replaces `{{ev:<id>.<field.path>}}`; raises `BadReference` for a missing record or field, or a literal digit outside placeholders and `SKU-`/`SUP-`/`WH-`/`PO-` ids
- `template_report(run_summary) -> str`

Code rules: a strategy with any `check_plan` violation is `block` whatever the critic says; a strategy the critic did not review is treated as unreviewed and not approvable. The critic receives no other agent's prose.

- [ ] **Step 1: Tests**

```python
def test_violation_forces_block(): ...
def test_omitted_strategy_is_not_approvable(): ...
def test_apply_changes_cannot_lower_target_or_safety_stock(): ...
def test_bundle_contains_no_supplier_reasons(): ...
def test_render_substitutes_values_and_formats_money(): ...   # "*_cents" -> "$5,400.00"
@pytest.mark.parametrize("body", ["cost {{ev:nope.x}}", "cost is $5,400"])
def test_render_rejects_bad_references_and_typed_numbers(body): ...
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement. Step 4: Run** — PASS.
- [ ] **Step 5: Commit message:** `feat: add critic and reporter agents`

### Task 12: Approval, execution and verification

**Files:** Create `supplychainx/execution/erp.py`, `tests/execution/test_erp.py`.

**Interfaces — Produces:**
- `snapshot_hash(inp: PlanningInput, plan: Plan) -> str` (sha256 of canonical JSON)
- `approve(session, run_id, strategy, user, reason: str | None, expected_hash, current_input: Callable[[], PlanningInput]) -> Approval` — raises `Stale`, `NotApprovable`, `ReasonRequired`
- `execute(session, approval_id) -> ExecutionResult(purchase_order_ids, transfer_order_ids)` — one transaction, idempotency key `f"{run_id}:{hash}"`
- `verify(session, approval_id) -> Verification(matches: bool, differences: list[str])`; outcome simulation is `simulate(..., SimConfig(runs=1, seed=seed + 1))`

Takes a Postgres advisory lock around approve and execute, so two approvals cannot use the same stock.

- [ ] **Step 1: Tests**

```python
def test_execute_without_approval_is_impossible(): ...
def test_double_execute_creates_one_set_of_orders(): ...
def test_stock_change_makes_approval_stale(): ...
def test_second_run_using_same_surplus_is_stale(): ...
def test_blocked_or_unsolved_strategy_not_approvable(): ...
def test_non_recommended_or_missing_target_needs_reason(): ...
def test_approving_wait_creates_no_orders(): ...
def test_failure_midway_creates_nothing(monkeypatch): ...
def test_approval_and_execution_are_audited(): ...
def test_verify_reports_a_tampered_order(): ...
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement. Step 4: Run** — PASS.
- [ ] **Step 5: Commit message:** `feat: add approval-gated mock ERP execution`

### Task 13: Workflow

**Files:** Create `supplychainx/workflow/{state,graph,runner}.py`, `tests/workflow/test_graph.py`.

**Interfaces — Produces:**
- `RunState` (TypedDict of JSON-safe values: `run_id`, `disruption`, `excluded`, `plans`, `sims`, `reviews`, `recommendation`, `revisions`, `flags`)
- `build_graph(deps: Deps(sessions, client, model: ForecastModel, settings), checkpointer)`
- `Runner(deps, checkpointer).start(request: DisruptionRequest(notice: str | None, disruption: Disruption | None), user) -> str`, `.confirm(run_id, disruption)`, `.decide(run_id, Decision(approve: bool, strategy, reason, expected_hash), user)`, `.rerun_critic(run_id)`, `.recover()`

Nodes and edges as in spec section 4; supplier analyst and transfer candidates run in parallel; confirmation and approval use `interrupt()` and `Command(resume=...)`; `PostgresSaver` in production, `InMemorySaver` in tests; each node writes `agent_steps` rows and sets the run state; the disruption, forecasts, simulation results and decision are also saved to `risk_events`, `demand_forecasts`, `simulation_runs` and `decisions`. Failure behavior is the spec section 11 table. A `block` with changes triggers one re-optimize; `needs_attention` if all strategies remain blocked. A stale approval recalculates and returns to `awaiting_approval`. Rejection ends in `rejected`.

- [ ] **Step 1: Tests** (seeded DB, `FakeClient`)

```python
def test_happy_path_form_input():    # awaiting_approval -> approve -> completed, orders exist, report rendered
def test_notice_waits_for_confirmation_and_uses_corrected_values()
def test_unparseable_notice_asks_for_form()         # no investigation steps recorded
def test_analyst_failure_uses_all_suppliers_and_flags()
def test_critic_failure_needs_attention_and_cannot_approve()  # then rerun_critic -> awaiting_approval
def test_block_revises_only_once()
def test_reporter_failure_uses_template()
def test_recover_resumes_from_checkpoint_after_restart()
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement. Step 4: Run** — PASS.
- [ ] **Step 5: Commit message:** `feat: orchestrate disruption recovery with LangGraph`

### Task 14: API

**Files:** Create `supplychainx/api/{main,auth}.py`, `api/routes/{disruptions,runs,data}.py`, `tests/api/test_api.py`; extend `scx seed` with users.

**Interfaces — Produces:** the routes in spec section 10, plus `POST /runs/{id}/review` (planner, reruns the critic). `GET /runs/{id}` returns `RunDetail(state, flags, disruption, parsed_notice, strategies: [{plan, sim, review, approvable, snapshot_hash}], recommendation, steps, evidence)`. `require_role("viewer"|"planner"|"approver")`. JWT bearer; passwords hashed; seed passwords from `SCX_SEED_{VIEWER,PLANNER,APPROVER}_PASSWORD`. Runs execute in a thread pool; `recover()` on startup. SSE streams new `agent_steps` rows and ends when the run is waiting or finished.

- [ ] **Step 1: Tests**

```python
@pytest.mark.parametrize("method,path,role,code", ROLE_MATRIX)   # anonymous 401, too low 403
def test_roles(method, path, role, code)
@pytest.mark.parametrize("days", [0, -1, 181])
def test_bad_delay_rejected(days)             # 422 with a message naming delay_days
def test_unknown_supplier_or_received_order_rejected()   # 422
def test_stale_approval_returns_409()
def test_end_to_end_over_http()
def test_events_stream_ends_at_approval()
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement. Step 4: Run** — PASS.
- [ ] **Step 5: Commit message:** `feat: add authenticated REST API and progress stream`

### Task 15: Web UI

**Files:** Create `web/` (Next.js App Router): `lib/api.ts`, `app/{login,page,disruptions/new,runs/[id],runs/[id]/report}`, `components/{Timeline,StrategyTable,StrategyChart,CriticFindings,ApprovalPanel}.tsx`, tests beside components, `e2e/demo.spec.ts`. Commands run from `web/`.

**Interfaces — Consumes:** the Task 14 API; TypeScript types generated from its OpenAPI schema (`openapi-typescript`).

Screens: overview (inventory risk, runs); new disruption (form, or notice text then a confirm step); run (timeline, table and chart, critic findings, approval panel); report. Costs show as total and as difference from `wait`. The panel disables blocked, unsolved and unreviewed strategies, and requires a reason for non-recommended or "misses target" ones. Fake mode shows a "scripted agent responses" banner. Use the `dataviz` skill for the chart and `frontend-design` for styling.

- [ ] **Step 1: Tests**

```tsx
it("shows misses target and keeps figures")
it("requires a reason for a non-recommended strategy")
it("disables a blocked strategy and says why")
it("hides approval from non-approvers")
it("shows stale approval message and reloads")
```

`demo.spec.ts`: log in, submit the demo delay, wait for approval, approve the recommendation, see the report (backend with `SCX_LLM_MODE=fake`).

- [ ] **Step 2: Run** `pnpm test` — FAIL. **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm test && pnpm build && pnpm exec playwright test` — PASS.
- [ ] **Step 5: Commit message:** `feat: add control tower web UI`

### Task 16: Benchmarks, CI, packaging and docs

**Files:** Create `evaluation/{run.py,greedy.py,datasets/notices.jsonl,datasets/broken_plans.py}`, `.github/workflows/ci.yml`, `backend/Dockerfile`, `web/Dockerfile`, `README.md`, `docs/architecture.md`; extend `docker-compose.yml`, `Makefile`.

**Interfaces — Produces:** `uv run python ../evaluation/run.py [--live] -> evaluation/reports/latest.md` with: forecast vs seasonal naive; optimizer total cost and lost units vs `greedy_reorder(inp) -> Plan` (order the shortfall from the cheapest alternative); run time. With `--live`: intake field accuracy on 20 notices (at least 4 with injected instructions), critic catch rate and false alarms, tokens and cost per run.

- [ ] **Step 1: Tests:** `greedy_reorder` plan passes `check_plan` on `tiny_input()`; dataset has 20 rows, 4 or more tagged `injection`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement**; CI runs ruff, mypy, pytest (Postgres service), `pnpm test`, `pnpm build` and the offline benchmarks. `docker compose up` starts Postgres, API and web; `make seed` migrates, seeds and trains.
- [ ] **Step 4: Verify** from a clean copy in the scratchpad: `docker compose up -d --build && make seed`, then the demo end to end in the browser. Ask the owner before any live-API run. Put only measured numbers in the README, and label data and ERP as synthetic.
- [ ] **Step 5: Commit message:** `chore: add benchmarks, CI, containers and documentation`
