import { expect, test } from "@playwright/test";
import { existsSync } from "node:fs";

test("a delay goes from report to approved orders", async ({ page }) => {
  if (existsSync("../.env")) process.loadEnvFile("../.env");
  const password = process.env.SCX_SEED_APPROVER_PASSWORD;
  expect(password, "set SCX_SEED_APPROVER_PASSWORD (scx init-env)").toBeTruthy();

  await page.goto("/login");
  await page.getByLabel("Username").fill("approver");
  await page.getByLabel("Password").fill(password!);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("scripted agent responses")).toBeVisible();

  await page.getByRole("link", { name: "Report a delay" }).click();
  await page.getByLabel("Supplier").selectOption("SUP-01");
  await page.getByRole("checkbox", { name: /PO-0001/ }).check();
  await page.getByRole("checkbox", { name: /PO-0002/ }).check();
  await page.getByLabel("Delay in days").fill("10");
  await page.getByRole("button", { name: "Analyze the delay" }).click();

  await expect(page.getByRole("heading", { name: "SUP-01 is 10 days late on PO-0001, PO-0002" }))
    .toBeVisible();
  const approve = page.getByRole("button", { name: "Approve plan" });
  await expect(approve).toBeVisible();
  await page.screenshot({ path: "test-results/run.png", fullPage: true });

  const reason = page.getByRole("textbox", { name: /Reason/ });
  await reason.fill("Checked in the browser test");
  await approve.click();
  await expect(page.getByRole("heading", { name: "Orders created match the approval" })).toBeVisible();

  await page.getByRole("link", { name: "Read the report" }).click();
  await expect(page.getByRole("heading", { name: "Recommendation" })).toBeVisible();
  await page.screenshot({ path: "test-results/report.png", fullPage: true });
});
