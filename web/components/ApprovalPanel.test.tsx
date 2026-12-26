import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api";
import { ApprovalPanel } from "./ApprovalPanel";
import { option } from "./fixtures";

afterEach(cleanup);

const strategies = [
  option("wait", { service: 0.7 }),
  option("alternative_supplier", { approvable: false, verdict: "block" }),
  option("combined"),
];

function setup(role: "viewer" | "planner" | "approver" = "approver",
  onDecide = vi.fn().mockResolvedValue(undefined)) {
  const onReload = vi.fn();
  render(<ApprovalPanel role={role} strategies={strategies} target={0.95}
    recommendation={{ strategy: "combined", meets_target: true }}
    onDecide={onDecide} onReload={onReload} />);
  return { onDecide, onReload, user: userEvent.setup() };
}

const approve = () => screen.getByRole("button", { name: "Approve plan" }) as HTMLButtonElement;

it("requires a reason for a non-recommended strategy", async () => {
  const { user, onDecide } = setup();
  expect(approve().disabled).toBe(false);
  await user.click(screen.getByRole("radio", { name: /Wait/ }));
  expect(approve().disabled).toBe(true);
  await user.type(screen.getByRole("textbox", { name: /Reason/ }), "stock is coming");
  await user.click(approve());
  expect(onDecide).toHaveBeenCalledWith({ approve: true, strategy: "wait",
    reason: "stock is coming", expected_hash: "hash-wait" });
});

it("disables a blocked strategy and says why", () => {
  setup();
  const blocked = screen.getByRole("radio", { name: /Alternative supplier/ }) as HTMLInputElement;
  expect(blocked.disabled).toBe(true);
  expect(screen.getByText("Blocked by the critic")).toBeTruthy();
});

it("hides approval from non-approvers", () => {
  setup("planner");
  expect(screen.queryByRole("button", { name: "Approve plan" })).toBeNull();
  expect(screen.getByText(/approver/)).toBeTruthy();
});

it("shows stale approval message and reloads", async () => {
  const stale = vi.fn().mockRejectedValue(new ApiError(409, "stale", "snapshot changed"));
  const { user, onReload } = setup("approver", stale);
  await user.click(approve());
  expect((await screen.findByRole("alert")).textContent).toMatch(/changed since/);
  expect(onReload).toHaveBeenCalled();
});

it("lists the orders the chosen plan would create", async () => {
  const withOrders = option("combined");
  withOrders.plan.purchases = [{ supplier_id: "SUP-02", product_id: "P-001", warehouse_id: "WH-1",
    qty: 1200, arrival_day: 5 }];
  withOrders.plan.transfers = [{ product_id: "P-002", from_warehouse_id: "WH-2",
    to_warehouse_id: "WH-1", qty: 30, dispatch_day: 0, arrival_day: 2 }];
  render(<ApprovalPanel role="approver" strategies={[withOrders, option("wait")]} target={0.95}
    recommendation={{ strategy: "combined", meets_target: true }}
    onDecide={vi.fn()} onReload={vi.fn()} />);
  expect(screen.getByText("Buy 1,200 of P-001 from SUP-02 for WH-1, arriving day 5")).toBeTruthy();
  expect(screen.getByText("Move 30 of P-002 from WH-2 to WH-1, arriving day 2")).toBeTruthy();
  await userEvent.setup().click(screen.getByRole("radio", { name: /Wait/ }));
  expect(screen.getByText("This plan creates no orders.")).toBeTruthy();
});
