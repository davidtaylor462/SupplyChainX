import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import Page from "@/app/runs/[id]/page";
import { get, post, type Role } from "@/lib/api";

vi.mock("next/navigation", () => ({ useParams: () => ({ id: "run-1" }) }));
vi.mock("@/components/Shell", () => ({
  Shell: ({ children }: { children: (role: Role) => ReactNode }) => <>{children("planner")}</>,
}));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()), get: vi.fn(), post: vi.fn(),
}));

const run = (over: Record<string, unknown> = {}) => ({
  id: "run-1", state: "needs_attention", flags: [], steps: [], strategies: [],
  disruption: { supplier_id: "SUP-01", po_ids: ["PO-0001"], delay_days: 10 },
  decidable: false, retryable: false, closable: true, ...over,
});
const heading = () => screen.findByRole("heading", { name: /SUP-01 is 10 days late/ });
const button = (name: string) => screen.getByRole("button", { name });

beforeEach(() => { vi.mocked(get).mockResolvedValue(run()); vi.mocked(post).mockResolvedValue({}); });
afterEach(() => { cleanup(); vi.resetAllMocks(); });

it("keeps the run on screen when a refresh fails, until one succeeds", async () => {
  const user = userEvent.setup();
  render(<Page />);
  await heading();
  vi.mocked(get).mockRejectedValueOnce(new Error("Bad Gateway"));
  await user.click(button("Run the critic again"));
  expect((await screen.findByRole("alert")).textContent).toContain("Bad Gateway");
  await heading();
  await user.click(button("Try again"));
  await heading();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("keeps the run on screen when an action fails", async () => {
  vi.mocked(post).mockRejectedValue(new Error("the run is running"));
  render(<Page />);
  await heading();
  await userEvent.setup().click(button("Run the critic again"));
  expect((await screen.findByRole("alert")).textContent).toContain("the run is running");
  await heading();
});

it("offers a way forward when the run never loaded", async () => {
  vi.mocked(get).mockRejectedValueOnce(new Error("Bad Gateway"));
  render(<Page />);
  expect((await screen.findByRole("alert")).textContent).toContain("Bad Gateway");
  await userEvent.setup().click(button("Try again"));
  await heading();
});

it("closes a stuck run only after a second click", async () => {
  const user = userEvent.setup();
  render(<Page />);
  await heading();
  await user.click(button("Close this run"));
  expect(post).not.toHaveBeenCalled();
  vi.mocked(get).mockResolvedValue(run({ state: "rejected", closable: false,
    rejection: { by: "pat", reason: null } }));
  await user.click(button("Close it for good"));
  expect(post).toHaveBeenCalledWith("/runs/run-1/close");
  expect(await screen.findByText("Closed by pat. Nothing was ordered.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Close this run" })).toBeNull();
});
