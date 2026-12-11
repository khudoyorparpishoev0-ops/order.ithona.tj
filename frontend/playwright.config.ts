import { existsSync } from "node:fs";
import { defineConfig } from "@playwright/test";

const PORT = 3100;
const MOCK_PORT = 8787;
// В облачной среде браузер предустановлен; локально используется браузер Playwright по умолчанию.
const preinstalled = "/opt/pw-browsers/chromium";

export default defineConfig({
  testDir: "tests/e2e",
  fullyParallel: true,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: "off",
    browserName: "chromium",
    launchOptions: existsSync(preinstalled) && process.env.PW_USE_PREINSTALLED === "1" ? { executablePath: preinstalled } : {},
  },
  // Тесты идут против собранного приложения (npm run build) и отдельного процесса mock-API.
  webServer: {
    command: `node scripts/dev-with-mock.mjs start`,
    env: { USE_MOCK_API: "1", MOCK_API_PORT: String(MOCK_PORT), PORT: String(PORT) },
    url: `http://127.0.0.1:${PORT}/login`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
