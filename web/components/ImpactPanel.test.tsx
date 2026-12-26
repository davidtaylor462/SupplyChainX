import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import { ImpactPanel } from "./ImpactPanel";

afterEach(cleanup);

it("says which products run short, where and when", () => {
  render(<ImpactPanel impact={{ affected_product_ids: ["SKU-001"], affected_order_line_ids: ["L1", "L2"],
    items: [
      { product_id: "SKU-001", warehouse_id: "WH-1", stockout_day: 6, short_units: 1200 },
      { product_id: "SKU-002", warehouse_id: "WH-1", stockout_day: null, short_units: 0 },
    ] }} />);
  expect(screen.getByText(/1 product runs short and 2 customer order lines are affected/)).toBeTruthy();
  expect(screen.getByRole("row", { name: /SKU-001 WH-1 6 1,200/ })).toBeTruthy();
  expect(screen.queryByText("SKU-002")).toBeNull();
});

it("says so when nothing runs short", () => {
  render(<ImpactPanel impact={{ affected_product_ids: [], affected_order_line_ids: [], items: [] }} />);
  expect(screen.getByText(/No shortage expected/)).toBeTruthy();
});
