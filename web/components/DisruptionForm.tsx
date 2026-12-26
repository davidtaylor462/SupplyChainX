"use client";

import { useEffect, useState } from "react";

import { get, type Disruption, type Order, type Supplier } from "@/lib/api";

export function DisruptionForm({ initial, submitLabel, onSubmit }: {
  initial?: Partial<Disruption>; submitLabel: string; onSubmit: (d: Disruption) => Promise<unknown>;
}) {
  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [orders, setOrders] = useState<Order[]>([]);
  const [supplier, setSupplier] = useState(initial?.supplier_id ?? "");
  const [chosen, setChosen] = useState<string[]>(initial?.po_ids ?? []);
  const [days, setDays] = useState(String(initial?.delay_days ?? ""));
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    get<Supplier[]>("/suppliers").then(setSuppliers, (e: Error) => setProblem(e.message));
    get<Order[]>("/orders").then(setOrders, (e: Error) => setProblem(e.message));
  }, []);

  const theirs = orders.filter((o) => o.supplier_id === supplier);
  const selected = chosen.filter((id) => theirs.some((o) => o.id === id));

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!selected.length) return setProblem("Choose at least one open order.");
    setBusy(true);
    setProblem(null);
    try {
      await onSubmit({ supplier_id: supplier, po_ids: selected, delay_days: Number(days) });
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "The request failed.");
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit}>
      <label className="field">
        Supplier
        <select value={supplier} required onChange={(e) => { setSupplier(e.target.value); setChosen([]); }}>
          <option value="">Choose a supplier</option>
          {suppliers.map((s) => <option key={s.id} value={s.id}>{s.id}: {s.name}</option>)}
        </select>
      </label>
      <fieldset>
        <legend>Delayed orders</legend>
        {!supplier && <p>Choose a supplier to see its open orders.</p>}
        {supplier && !theirs.length && <p>This supplier has no open orders.</p>}
        {theirs.map((order) => (
          <div key={order.id} className="choice">
            <label>
              <input type="checkbox" checked={selected.includes(order.id)}
                onChange={(e) => setChosen(e.target.checked
                  ? [...selected, order.id] : selected.filter((id) => id !== order.id))} />
              {order.id}, due {order.due_date}, {order.products} products
            </label>
          </div>
        ))}
      </fieldset>
      <label className="field">
        Delay in days
        <input type="number" min={1} max={180} required value={days}
          onChange={(e) => setDays(e.target.value)} />
      </label>
      {problem && <p role="alert" className="bad">{problem}</p>}
      <button type="submit" className="primary" disabled={busy}>{submitLabel}</button>
    </form>
  );
}
