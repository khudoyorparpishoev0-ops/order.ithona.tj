import { existsSync } from "node:fs";
import { defineConfig, devices } from "@playwright/test";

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
  // Устройства для независимой проверки мобильных браузеров (AGENT-05): файлы *.mobile.spec.ts.
  // В среде установлен только Chromium: профили iPhone и iPad эмулируют экран, касания и user agent на движке
  // Chromium; проверка в настоящем Safari (WebKit) остаётся отдельным пунктом на реальном устройстве.
  projects: [
    { name: "desktop", testIgnore: /\.mobile\.spec\.ts$/ },
    { name: "iphone", testMatch: /\.mobile\.spec\.ts$/, use: { ...devices["iPhone 13"], browserName: "chromium", defaultBrowserType: "chromium" } },
    { name: "android", testMatch: /\.mobile\.spec\.ts$/, use: { ...devices["Pixel 7"], browserName: "chromium" } },
    { name: "tablet", testMatch: /\.mobile\.spec\.ts$/, use: { ...devices["iPad (gen 7)"], browserName: "chromium", defaultBrowserType: "chromium" } },
  ],
  // Тесты идут против собранного приложения (npm run build) и отдельного процесса mock-API.
  webServer: {
    command: `node scripts/dev-with-mock.mjs start`,
    env: { USE_MOCK_API: "1", MOCK_API_PORT: String(MOCK_PORT), PORT: String(PORT) },
    url: `http://127.0.0.1:${PORT}/login`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
