import type { Step } from "@/lib/api";

const NAMES: Record<string, string> = {
  intake: "Read the notice",
  forecast_and_impact: "Forecast demand and find shortages",
  supplier_analyst: "Assess alternative suppliers",
  transfer_candidates: "Look for spare stock",
  optimize: "Optimize each strategy",
  simulate: "Simulate each plan",
  revise: "Revise the plans",
  critic: "Critic review",
  reporter: "Write the report",
  verify: "Check the orders created",
};

// "done" is a calculation step; the other two are normal model stop reasons.
const OK = ["done", "end_turn", "tool_use", "pause_turn"];

export function Timeline({ steps, working }: { steps: Step[]; working: boolean }) {
  return (
    <section className="panel">
      <h2>Progress</h2>
      <ol className="timeline">
        {steps.map((step) => (
          <li key={step.seq} className={OK.includes(step.status) ? "" : "failed"}>
            {NAMES[step.name] ?? step.name}
            <small>
              {OK.includes(step.status) ? "" : `${step.status}. `}
              {step.output_tokens > 0 && `${step.input_tokens + step.output_tokens} tokens`}
            </small>
          </li>
        ))}
        {working && <li className="working" aria-live="polite">Working</li>}
      </ol>
    </section>
  );
}
