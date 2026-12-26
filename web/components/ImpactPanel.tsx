import type { RunDetail } from "@/lib/api";
import { units } from "@/lib/format";

export function ImpactPanel({ impact }: { impact: NonNullable<RunDetail["impact"]> }) {
  const short = impact.items
    .filter((item) => item.short_units > 0)
    .sort((a, b) => (a.stockout_day ?? 0) - (b.stockout_day ?? 0));
  const products = impact.affected_product_ids.length;
  const lines = impact.affected_order_line_ids.length;

  return (
    <section className="panel">
      <h2>What is affected</h2>
      {!short.length ? (
        <p>No shortage expected: stock and incoming orders cover demand despite the delay.</p>
      ) : (
        <>
          <p>
            If nothing is done, {products} {products === 1 ? "product runs" : "products run"} short and{" "}
            {lines} customer order {lines === 1 ? "line is" : "lines are"} affected.
          </p>
          <div className="table-scroll scroll">
            <table>
              <thead>
                <tr><th>Product</th><th>Warehouse</th><th className="num">Runs out on day</th>
                  <th className="num">Units short</th></tr>
              </thead>
              <tbody>
                {short.map((item) => (
                  <tr key={`${item.product_id}-${item.warehouse_id}`}>
                    <td>{item.product_id}</td><td>{item.warehouse_id}</td>
                    <td className="num">{item.stockout_day}</td>
                    <td className="num">{units(item.short_units)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
