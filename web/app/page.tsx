"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { Shell } from "@/components/Shell";
import { get, type InventoryRisk, type RunSummary } from "@/lib/api";

function Overview() {
  const [runs, setRuns] = useState<RunSummary[] | null>(null);
  const [stock, setStock] = useState<InventoryRisk[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    const failed = (error: Error) => setProblem(error.message);
    get<RunSummary[]>("/runs").then(setRuns, failed);
    get<InventoryRisk[]>("/inventory").then(setStock, failed);
  }, []);

  return (
    <>
      <h1>Overview</h1>
      {problem && <p role="alert" className="notice bad">{problem}</p>}
      <section className="panel">
        <h2>Disruption runs</h2>
        {runs?.length === 0 && <p>No runs yet. Report a delay to start one.</p>}
        {!!runs?.length && (
          <div className="table-scroll">
            <table>
              <thead><tr><th>Run</th><th>Disruption</th><th>State</th><th>Started</th></tr></thead>
              <tbody>
                {runs.map((run) => (
                  <tr key={run.id}>
                    <td><Link href={`/runs/${run.id}`}>{run.id}</Link></td>
                    <td>{run.disruption
                      ? `${run.disruption.supplier_id}, ${run.disruption.delay_days} days late`
                      : "Notice not yet confirmed"}</td>
                    <td>{run.state.replaceAll("_", " ")}</td>
                    <td>{new Date(run.created_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <section className="panel">
        <h2>Stock with less than two weeks of cover</h2>
        {stock?.length === 0 && <p>Every stock line has at least two weeks of cover.</p>}
        {!!stock?.length && (
          <div className="table-scroll">
            <table>
              <thead>
                <tr><th>Product</th><th>Warehouse</th><th className="num">On hand</th>
                  <th className="num">Sold per day</th><th className="num">Days of cover</th></tr>
              </thead>
              <tbody>
                {stock.slice(0, 15).map((line) => (
                  <tr key={`${line.product_id}-${line.warehouse_id}`}>
                    <td>{line.product_id}</td><td>{line.warehouse_id}</td>
                    <td className="num">{line.qty}</td><td className="num">{line.daily_demand}</td>
                    <td className="num">{line.days_of_cover}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}

export default function Page() {
  return <Shell>{() => <Overview />}</Shell>;
}
