import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import { ApprovalPanel } from "./ApprovalPanel";
import { CriticFindings } from "./CriticFindings";
import { StrategyTable } from "./StrategyTable";
import { option } from "./fixtures";

afterEach(cleanup);

const strategies = [
  option("wait"),
  option("combined", { verdict: "concerns", findings: ["Depends on the delayed order."] }),
];

it("names the verdict in words", () => {
  render(<CriticFindings strategies={strategies} />);
  expect(screen.getByText("Combined: Has concerns")).toBeTruthy();
  expect(screen.getByText("Wait: Passed")).toBeTruthy();
});

it("flags a strategy with concerns in the table", () => {
  render(<StrategyTable target={0.95} recommended="combined" strategies={strategies} />);
  const combined = screen.getByRole("row", { name: /Combined/ });
  expect(within(combined).getByText("Critic has concerns")).toBeTruthy();
  const wait = screen.getByRole("row", { name: /Wait/ });
  expect(within(wait).queryByText("Critic has concerns")).toBeNull();
});

it("puts the concerns in front of the approver for the plan they picked", async () => {
  render(<ApprovalPanel role="approver" strategies={strategies} target={0.95}
    recommendation={{ strategy: "combined", meets_target: true }}
    onDecide={vi.fn()} onReload={vi.fn()} />);
  expect(screen.getByText("The critic has concerns about this plan")).toBeTruthy();
  expect(screen.getByText("Depends on the delayed order.")).toBeTruthy();
  await userEvent.setup().click(screen.getByRole("radio", { name: /Wait/ }));
  expect(screen.queryByText("The critic has concerns about this plan")).toBeNull();
  expect(screen.queryByText("Depends on the delayed order.")).toBeNull();
});
