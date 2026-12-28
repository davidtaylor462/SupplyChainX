import type { StrategyName, StrategyOption } from "./api";

export const STRATEGY_LABELS: Record<StrategyName, string> = {
  wait: "Wait",
  alternative_supplier: "Alternative supplier",
  transfer: "Transfer stock",
  combined: "Combined",
};

const dollars = new Intl.NumberFormat("en-US", {
  style: "currency", currency: "USD", maximumFractionDigits: 0,
});
export const money = (cents: number) => dollars.format(cents / 100);
export const units = (value: number) => Math.round(value).toLocaleString("en-US");
export const percent = (value: number) => `${(value * 100).toFixed(1)}%`;

export const VERDICT_LABELS: Record<string, string> = {
  pass: "Passed", concerns: "Has concerns", block: "Blocked", unreviewed: "Not reviewed",
};

export function versusWait(cost: number, wait: number | undefined): string {
  if (wait === undefined) return "not available";
  const difference = cost - wait;
  if (difference === 0) return "same";
  return `${money(Math.abs(difference))} ${difference < 0 ? "less" : "more"}`;
}

export function worstService(option: StrategyOption): number | null {
  if (!option.sim) return null;
  return Math.min(1, ...Object.values(option.sim.service_by_product));
}

export function missesTarget(option: StrategyOption, target: number): boolean {
  const worst = worstService(option);
  return worst !== null && worst < target;
}

/** Why a strategy cannot be approved, or null when it can. */
export function blockedReason(option: StrategyOption): string | null {
  if (option.approvable) return null;
  if (option.plan.status !== "optimal" && option.plan.status !== "feasible") {
    return `No plan was found (${option.plan.status})`;
  }
  return option.verdict === "block" ? "Blocked by the critic" : "Not reviewed yet";
}

/** Rows for the chart. Savings are measured against waiting, which is zero by definition. */
export function chartRows(strategies: StrategyOption[]) {
  const wait = strategies.find((s) => s.plan.strategy === "wait")?.sim?.cost_mean_cents;
  return strategies.filter((s) => s.sim).map((s) => ({
    name: STRATEGY_LABELS[s.plan.strategy],
    saved: (wait ?? s.sim!.cost_mean_cents) - s.sim!.cost_mean_cents,
    lost: s.sim!.lost_units_mean,
    service: worstService(s)!,
  }));
}

export const savedLabel = (cents: number) => (cents < 0 ? `${money(-cents)} more` : money(cents));
