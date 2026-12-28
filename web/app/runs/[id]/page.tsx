"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { ApprovalPanel } from "@/components/ApprovalPanel";
import { CriticFindings } from "@/components/CriticFindings";
import { DisruptionForm } from "@/components/DisruptionForm";
import { ImpactPanel } from "@/components/ImpactPanel";
import { Shell } from "@/components/Shell";
import { StrategyChart } from "@/components/StrategyChart";
import { StrategyTable } from "@/components/StrategyTable";
import { Timeline } from "@/components/Timeline";
import { get, post, watchRun, type Role, type RunDetail } from "@/lib/api";
import { percent, units } from "@/lib/format";

const ACTIVE = ["running", "executing"];
const FLAGS: Record<string, string> = {
  intake_failed: "The notice could not be read. Enter the details in the form.",
  supplier_analyst_failed: "Supplier assessment failed, so every eligible supplier was considered.",
  suppliers_not_assessed: "Some suppliers were not assessed and were considered anyway.",
  critic_failed: "The critic review failed. Approval is off until it runs successfully.",
  all_strategies_blocked: "The critic blocked every strategy.",
  report_template_used: "The report writer failed; a template report with the same figures is shown.",
  recalculated_after_change: "Stock or orders changed, so the figures were recalculated.",
  execution_failed: "Creating the orders failed. Nothing was created; approving again is safe.",
  disruption_closed: "An order in this delay has been received or removed, so the run was closed. " +
    "Nothing was ordered.",
  verification_failed: "The orders created do not match what was approved. Check them by hand.",
  error: "The run stopped on an error.",
};

function Run({ id, role }: { id: string; role: Role }) {
  const [run, setRun] = useState<RunDetail | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [closing, setClosing] = useState(false);
  const [version, setVersion] = useState(0);

  // A failed refresh leaves the run on screen; the next successful one clears the notice.
  const load = useCallback(
    () => get<RunDetail>(`/runs/${id}`).then(
      (next) => { setRun(next); setLoadError(null); },
      (e: Error) => setLoadError(e.message)), [id]);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => { void load(); }, [load, version]);

  const working = !!run && ACTIVE.includes(run.state);
  useEffect(() => {
    if (!working) return;
    const stop = new AbortController();
    // The poll covers a proxy that holds the event stream back.
    const poll = window.setInterval(() => void load(), 3000);
    watchRun(id, () => void load(), stop.signal).then(() => void load(), () => {});
    return () => { window.clearInterval(poll); stop.abort(); };
  }, [id, working, load]);

  const retryLoad = (
    <button type="button" onClick={() => void load()}>Try again</button>
  );
  if (!run) {
    return loadError
      ? <div role="alert" className="notice bad"><p>{loadError}</p>{retryLoad}</div>
      : <p>Loading the run.</p>;
  }

  function act(action: "retry" | "review" | "close") {
    setActionError(null);
    post(`/runs/${id}/${action}`).then(reload, (e: Error) => setActionError(e.message));
  }

  const d = run.disruption;
  const planner = role !== "viewer";
  const target = run.service_target ?? 0.95;

  return (
    <>
      <h1>{d ? `${d.supplier_id} is ${d.delay_days} days late on ${d.po_ids.join(", ")}`
        : run.state === "rejected" ? "Supplier notice" : "Confirm what the notice says"}</h1>
      <p>
        Run {run.id}, {run.state.replaceAll("_", " ")}.{" "}
        {run.report && <Link href={`/runs/${run.id}/report`}>Read the report</Link>}
      </p>
      {loadError && (
        <div role="alert" className="notice bad">
          <p>This page could not be refreshed, so it may be out of date. {loadError}</p>
          {retryLoad}
        </div>
      )}
      {actionError && <p role="alert" className="notice bad">{actionError}</p>}
      {run.flags.map((flag) => <p key={flag} className="notice warn">{FLAGS[flag] ?? flag}</p>)}

      {run.retryable && planner && (
        <div className="actions">
          <button type="button" className="primary" onClick={() => act("retry")}>
            Try the failed step again
          </button>
        </div>
      )}
      {!!run.parsed_notice?.rejected.length && run.state === "awaiting_confirmation" && (
        <div className="notice warn">
          <p>Parts of the notice could not be used. Check them before confirming.</p>
          <ul>{run.parsed_notice.rejected.map((line) => <li key={line}>{line}</li>)}</ul>
        </div>
      )}

      {run.state === "awaiting_confirmation" && planner && (
        <div className="columns">
          <section className="panel">
            <h2>What the notice says</h2>
            <p className="report"><span>{run.notice}</span></p>
          </section>
          <section className="panel">
            <h2>Check the details</h2>
            <DisruptionForm submitLabel="Confirm and analyze"
              initial={{ supplier_id: run.parsed_notice?.supplier_id ?? "",
                po_ids: run.parsed_notice?.po_ids ?? [],
                delay_days: run.parsed_notice?.delay_days ?? undefined }}
              onSubmit={async (body) => { await post(`/runs/${id}/confirm`, body); reload(); }} />
          </section>
        </div>
      )}

      {run.outcome && (
        <section className="panel">
          <h2>{run.outcome.matches_approval
            ? "Orders created match the approval" : "Orders created do not match the approval"}</h2>
          <p>
            Simulated result: {units(run.outcome.simulated_lost_units)} units lost, worst service{" "}
            {percent(run.outcome.simulated_worst_service)}. The ERP is simulated.
          </p>
          {run.outcome.differences.map((line) => <p key={line} className="bad">{line}</p>)}
        </section>
      )}
      {run.rejection && run.state === "rejected" && (
        <p className="notice">
          Closed by {run.rejection.by}. Nothing was ordered.
          {run.rejection.reason && ` Reason: ${run.rejection.reason}`}
        </p>
      )}
      {run.state === "needs_attention" && planner && !run.outcome && (
        <div className="actions">
          <button type="button" className="primary" onClick={() => act("review")}>
            Run the critic again
          </button>
        </div>
      )}

      {run.closable && planner && (
        <div className="actions">
          {closing ? (
            <>
              <button type="button" onClick={() => { setClosing(false); act("close"); }}>
                Close it for good
              </button>
              <button type="button" onClick={() => setClosing(false)}>Keep it open</button>
            </>
          ) : (
            <button type="button" onClick={() => setClosing(true)}>Close this run</button>
          )}
        </div>
      )}

      <div className="columns">
        <div className="stack">
          {run.impact && <ImpactPanel impact={run.impact} />}
          {run.strategies.length > 0 && (
            <>
              <section className="panel">
                <h2>Strategies</h2>
                <StrategyTable strategies={run.strategies} target={target}
                  recommended={run.recommendation?.strategy ?? null} />
                <p>Service target {percent(target)} for every affected product. Data is synthetic.</p>
              </section>
              <section className="panel"><StrategyChart strategies={run.strategies} /></section>
              <CriticFindings strategies={run.strategies} />
              {!!run.supplier_assessment?.verdicts.length && (
                <section className="panel">
                  <h2>Supplier assessment</h2>
                  <dl className="findings">
                    {run.supplier_assessment.verdicts.map((v) => (
                      <div key={v.supplier_id}>
                        <dt>{v.supplier_id}: {v.decision === "exclude" ? "Excluded" : "Used"}</dt>
                        <dd>{v.reason}</dd>
                      </div>
                    ))}
                  </dl>
                </section>
              )}
            </>
          )}
        </div>
        <div className="stack">
          {run.decidable && (
            <ApprovalPanel key={run.strategies.map((s) => s.snapshot_hash).join()} role={role}
              strategies={run.strategies} recommendation={run.recommendation} target={target}
              onDecide={(decision) => post(`/runs/${id}/approval`, decision)} onReload={reload} />
          )}
          <Timeline steps={run.steps} working={working} />
        </div>
      </div>
    </>
  );
}

export default function Page() {
  const { id } = useParams<{ id: string }>();
  return <Shell>{(role) => <Run id={id} role={role} />}</Shell>;
}
