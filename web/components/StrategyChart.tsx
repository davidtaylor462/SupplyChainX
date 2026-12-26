"use client";

import { Bar, BarChart, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import type { StrategyOption } from "@/lib/api";
import { chartRows, percent, savedLabel, units } from "@/lib/format";

/** One measure per chart: the three have different scales and must not share an axis. */
export function StrategyChart({ strategies }: { strategies: StrategyOption[] }) {
  const rows = chartRows(strategies);
  const charts = [
    { key: "saved", title: "Saved compared with waiting", format: savedLabel },
    { key: "lost", title: "Units lost", format: units },
    { key: "service", title: "Worst product service level", format: percent },
  ] as const;

  return (
    <div className="charts">
      {charts.map(({ key, title, format }) => (
        <figure key={key}>
          <figcaption>{title}</figcaption>
          <ResponsiveContainer width="100%" height={rows.length * 34 + 8}>
            <BarChart data={rows} layout="vertical" margin={{ left: 0, right: 72, top: 0, bottom: 0 }}>
              <XAxis type="number" hide 
                domain={key === "service" ? [0, 1]
                  : [(min: number) => Math.min(0, min), (max: number) => Math.max(0, max)]} />
              <YAxis type="category" dataKey="name" width={128} tickLine={false}
                axisLine={{ stroke: "#c3c2b7" }} tick={{ fill: "#52514e", fontSize: 13 }} />
              <Tooltip formatter={(value) => [format(Number(value)), title]}
                cursor={{ fill: "rgba(11,11,11,0.05)" }} />
              <Bar dataKey={key} fill="#2a78d6" barSize={16} radius={[0, 4, 4, 0]}
                isAnimationActive={false}>
                <LabelList dataKey={key} content={({ x, y, width, height, value }) => (
                  // Right of whichever end is further right, so a negative bar's label stays clear.
                  <text x={Math.max(Number(x), Number(x) + Number(width)) + 6}
                    y={Number(y) + Number(height) / 2} dy="0.35em" fill="#14232b" fontSize={13}>
                    {format(Number(value))}
                  </text>
                )} />
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </figure>
      ))}
    </div>
  );
}
