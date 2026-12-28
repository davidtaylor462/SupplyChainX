import type { StrategyName, StrategyOption } from "@/lib/api";
import {
  blockedReason, missesTarget, money, percent, STRATEGY_LABELS, units, versusWait, worstService,
} from "@/lib/format";

export function StrategyTable({ strategies, recommended, target }: {
  strategies: StrategyOption[]; recommended: StrategyName | null; target: number;
}) {
  const wait = strategies.find((s) => s.plan.strategy === "wait")?.sim?.cost_mean_cents;
  return (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            <th scope="col">Strategy</th>
            <th scope="col" className="num">Average net cost</th>
            <th scope="col" className="num">Compared with waiting</th>
            <th scope="col" className="num">Units lost</th>
            <th scope="col" className="num">Worst service</th>
            <th scope="col">Stockout risk</th>
          </tr>
        </thead>
        <tbody>
          {strategies.map((option) => {
            const { plan, sim } = option;
            const worst = worstService(option);
            const blocked = blockedReason(option);
            return (
              <tr key={plan.strategy} className={plan.strategy === recommended ? "picked" : undefined}>
                <th scope="row">
                  {STRATEGY_LABELS[plan.strategy]}
                  {plan.strategy === recommended && <span className="tag good">Recommended</span>}
                  {missesTarget(option, target) && <span className="tag warn">Misses target</span>}
                  {option.verdict === "concerns" && <span className="tag warn">Critic has concerns</span>}
                  {blocked && <span className="tag bad">{blocked}</span>}
                </th>
                <td className="num">{sim ? money(sim.cost_mean_cents) : "none"}</td>
                <td className="num">
                  {!sim ? "none" : plan.strategy === "wait" ? "baseline" : versusWait(sim.cost_mean_cents, wait)}
                </td>
                <td className="num">{sim ? units(sim.lost_units_mean) : "none"}</td>
                <td className="num">{worst === null ? "none" : percent(worst)}</td>
                <td>{sim?.risk ?? "none"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="hint">
        Net cost is spending, holding and lost sales, less the value of stock left at the end, averaged
        over the simulated runs. It is negative when that stock is worth more, so compare strategies by
        the difference.
      </p>
    </div>
  );
}
