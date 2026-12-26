import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import { chartRows, savedLabel } from "@/lib/format";
import { StrategyTable } from "./StrategyTable";
import { option } from "./fixtures";

afterEach(cleanup);

it("shows misses target and keeps figures", () => {
  render(<StrategyTable target={0.95} recommended="combined" strategies={[
    option("wait", { service: 0.787, cost: 2_000_000, lost: 2224 }),
    option("combined", { service: 0.968, cost: 1_500_000, lost: 315 }),
  ]} />);
  const wait = screen.getByRole("row", { name: /Wait/ });
  expect(within(wait).getByText("Misses target")).toBeTruthy();
  expect(within(wait).getByText("78.7%")).toBeTruthy();
  expect(within(wait).getByText("$20,000")).toBeTruthy();
  expect(within(wait).getByText("2,224")).toBeTruthy();
  const combined = screen.getByRole("row", { name: /Combined/ });
  expect(within(combined).getByText("$5,000 less")).toBeTruthy();
  expect(within(combined).queryByText("Misses target")).toBeNull();
});

it("explains a negative net cost and charts savings against waiting", () => {
  const strategies = [option("wait", { cost: -6_736_900 }), option("combined", { cost: -10_413_700 }),
    option("transfer", { cost: -6_000_000 })];
  render(<StrategyTable target={0.95} recommended="combined" strategies={strategies} />);
  expect(screen.getByRole("columnheader", { name: "Average net cost" })).toBeTruthy();
  expect(screen.getByText(/negative when that stock is worth more/)).toBeTruthy();
  expect(chartRows(strategies).map((r) => r.saved)).toEqual([0, 3_676_800, -736_900]);
  expect(savedLabel(-736_900)).toBe("$7,369 more");
});

it("compares strategies by average cost, which is what the recommendation ranks", () => {
  const skewed = (name: "wait" | "combined", mean: number, median: number) => {
    const base = option(name);
    return { ...base, sim: { ...base.sim!, cost_mean_cents: mean, cost_p50_cents: median } };
  };
  const strategies = [skewed("wait", 2_000_000, 1_000_000), skewed("combined", 1_500_000, 1_200_000)];
  render(<StrategyTable target={0.95} recommended="combined" strategies={strategies} />);
  expect(screen.getByRole("columnheader", { name: "Average net cost" })).toBeTruthy();
  const combined = screen.getByRole("row", { name: /Combined/ });
  expect(within(combined).getByText("$15,000")).toBeTruthy();
  expect(within(combined).getByText("$5,000 less")).toBeTruthy();
  expect(chartRows(strategies).map((r) => r.saved)).toEqual([0, 500_000]);
});
