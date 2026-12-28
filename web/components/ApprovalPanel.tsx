"use client";

import { useState } from "react";

import { ApiError, type Decision, type Recommendation, type Role, type StrategyOption } from "@/lib/api";
import { blockedReason, missesTarget, STRATEGY_LABELS, money, units } from "@/lib/format";

function PlanOrders({ plan }: { plan: StrategyOption["plan"] }) {
  const lines = [
    ...(plan.purchases ?? []).map((p) =>
      `Buy ${units(p.qty)} of ${p.product_id} from ${p.supplier_id} for ${p.warehouse_id}, ` +
      `arriving day ${p.arrival_day}`),
    ...(plan.transfers ?? []).map((t) =>
      `Move ${units(t.qty)} of ${t.product_id} from ${t.from_warehouse_id} to ${t.to_warehouse_id}, ` +
      `arriving day ${t.arrival_day}`),
  ];
  if (!lines.length) return <p className="hint">This plan creates no orders.</p>;
  return (
    <details className="orders" open>
      <summary>Orders this plan creates ({lines.length}, spending {money(plan.spend_cents)})</summary>
      <ul>{lines.map((line, index) => <li key={index}>{line}</li>)}</ul>
    </details>
  );
}

function Concerns({ option }: { option: StrategyOption }) {
  if (option.verdict !== "concerns") return null;
  const findings = option.review?.findings ?? [];
  return (
    <div className="notice warn concerns">
      <p>The critic has concerns about this plan</p>
      {findings.length > 0 && (
        <details>
          <summary>Read them ({findings.length})</summary>
          <ul>{findings.map((finding, index) => <li key={index}>{finding.text}</li>)}</ul>
        </details>
      )}
    </div>
  );
}

export function ApprovalPanel({ role, strategies, recommendation, target, onDecide, onReload }: {
  role: Role; strategies: StrategyOption[]; recommendation: Recommendation | null; target: number;
  onDecide: (decision: Decision) => Promise<unknown>; onReload: () => void;
}) {
  const [choice, setChoice] = useState<string | null>(recommendation?.strategy ?? null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  if (role !== "approver") {
    return <section className="panel"><p>Only an approver can approve or reject this plan.</p></section>;
  }

  const chosen = strategies.find((s) => s.plan.strategy === choice);
  const why = chosen && chosen.plan.strategy !== recommendation?.strategy
    ? "it is not the recommended strategy"
    : chosen && missesTarget(chosen, target) ? "it misses the service target" : null;
  const ready = !!chosen && chosen.approvable && (!why || reason.trim() !== "") && !busy;

  async function send(decision: Decision) {
    setBusy(true);
    setProblem(null);
    try {
      await onDecide(decision);
    } catch (error) {
      if (error instanceof ApiError && error.code === "stale") {
        setProblem("Stock or the plan changed since this was calculated. It is being " +
          "recalculated. Check the new figures before approving.");
      } else {
        setProblem(error instanceof Error ? error.message : "The request failed.");
      }
    } finally {
      setBusy(false);
      onReload();
    }
  }

  return (
    <section className="panel">
      <h2>Decide</h2>
      <fieldset>
        <legend>Strategy to carry out</legend>
        {strategies.map((option) => {
          const name = option.plan.strategy;
          const blocked = blockedReason(option);
          return (
            <div key={name} className="choice">
              <label>
                <input type="radio" name="strategy" value={name} checked={choice === name}
                  disabled={!!blocked} onChange={() => setChoice(name)} />
                {STRATEGY_LABELS[name]}
                {recommendation?.strategy === name ? " (recommended)" : ""}
              </label>
              {blocked && <small>{blocked}</small>}
            </div>
          );
        })}
      </fieldset>
      {chosen && <Concerns option={chosen} />}
      {chosen && <PlanOrders plan={chosen.plan} />}
      <label className="field">
        Reason{why ? ` (required because ${why})` : " (optional)"}
        <textarea value={reason} rows={3} onChange={(e) => setReason(e.target.value)} />
      </label>
      {problem && <p role="alert" className="notice warn">{problem}</p>}
      <div className="actions">
        <button type="button" className="primary" disabled={!ready}
          onClick={() => send({ approve: true, strategy: chosen!.plan.strategy,
            reason: reason.trim() || null, expected_hash: chosen!.snapshot_hash })}>
          Approve plan
        </button>
        <button type="button" disabled={busy}
          onClick={() => send({ approve: false, strategy: null, reason: reason.trim() || null,
            expected_hash: null })}>
          Reject all
        </button>
      </div>
    </section>
  );
}
