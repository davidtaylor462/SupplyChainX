import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  timeout: 240_000,
  expect: { timeout: 180_000 },
  use: { baseURL: "http://127.0.0.1:3031", trace: "retain-on-failure" },
  webServer: [
    { command: "./e2e/start-api.sh", url: "http://127.0.0.1:8031/meta", timeout: 240_000 },
    {
      command: "pnpm exec next build && pnpm exec next start -p 3031",
      url: "http://127.0.0.1:3031/login",
      env: { API_URL: "http://127.0.0.1:8031" },
      timeout: 240_000,
    },
  ],
});
