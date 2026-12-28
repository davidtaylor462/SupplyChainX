import type { StrategyOption } from "@/lib/api";
import { STRATEGY_LABELS, VERDICT_LABELS } from "@/lib/format";

export function CriticFindings({ strategies }: { strategies: StrategyOption[] }) {
  return (
    <section className="panel">
      <h2>Critic review</h2>
      <dl className="findings">
        {strategies.map(({ plan, verdict, review }) => (
          <div key={plan.strategy}>
            <dt>{STRATEGY_LABELS[plan.strategy]}: {VERDICT_LABELS[verdict] ?? verdict}</dt>
            {(review?.findings ?? []).map((finding, index) => <dd key={index}>{finding.text}</dd>)}
          </div>
        ))}
      </dl>
    </section>
  );
}
