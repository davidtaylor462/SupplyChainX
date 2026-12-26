import type { StrategyName, StrategyOption } from "@/lib/api";

export function option(name: StrategyName, over: { service?: number; approvable?: boolean;
  verdict?: StrategyOption["verdict"]; status?: StrategyOption["plan"]["status"];
  cost?: number; lost?: number; findings?: string[] } = {}): StrategyOption {
  const { service = 0.97, approvable = true, verdict = "pass", status = "optimal",
    cost = 1_000_000, lost = 12, findings = [] } = over;
  return {
    plan: { strategy: name, status, meets_target: service >= 0.95, objective_cents: cost, purchases: [], transfers: [],
      spend_cents: 500_000, holding_cents: 0, lost_sales_cents: 0, lost_margin_cents: 0,
      leftover_credit_cents: 0, total_cost_cents: cost, lost_units: lost },
    sim: { strategy: name, cost_mean_cents: cost, cost_p50_cents: cost, cost_p90_cents: cost,
      lost_units_mean: lost, service_by_product: { "P-001": service }, order_lines_affected_mean: 0,
      delay_days_mean: 0, peak_utilization: 0.5, stockout_probability: 0.2, risk: "medium" },
    review: { strategy: name, verdict: verdict === "block" ? "block" : "pass",
      findings: findings.map((text) => ({ text, evidence_ids: [] })) },
    verdict, approvable, snapshot_hash: `hash-${name}`,
  };
}
