import type { StrategyOption } from "@/lib/api";
import { STRATEGY_LABELS } from "@/lib/format";

const VERDICTS: Record<string, string> = {
  pass: "Passed", pass_with_warnings: "Passed with warnings", block: "Blocked", unreviewed: "Not reviewed",
};

export function CriticFindings({ strategies }: { strategies: StrategyOption[] }) {
  return (
    <section className="panel">
      <h2>Critic review</h2>
      <dl className="findings">
        {strategies.map(({ plan, verdict, review }) => (
          <div key={plan.strategy}>
            <dt>{STRATEGY_LABELS[plan.strategy]}: {VERDICTS[verdict] ?? verdict}</dt>
            {(review?.findings ?? []).map((finding, index) => <dd key={index}>{finding.text}</dd>)}
          </div>
        ))}
      </dl>
    </section>
  );
}
