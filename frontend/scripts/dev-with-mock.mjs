// Запуск разработки с mock-API. Работает только при явном флаге USE_MOCK_API=1
// и никогда — при NODE_ENV=production: mock не должен оказаться на рабочем сервере.
import { spawn } from "node:child_process";

if (process.env.USE_MOCK_API !== "1") {
  console.error("Mock выключен. Для запуска: USE_MOCK_API=1 npm run dev:mock");
  process.exit(1);
}
if (process.env.NODE_ENV === "production") {
  console.error("Mock-API запрещён в production.");
  process.exit(1);
}
const port = process.env.MOCK_API_PORT ?? "8787";
const mode = process.argv[2] === "start" ? "start" : "dev";
const env = { ...process.env, NEXT_TELEMETRY_DISABLED: "1", MOCK_API_PORT: port, API_BASE_URL: `http://127.0.0.1:${port}` };
const children = [
  spawn(process.execPath, ["mock/server.mjs"], { stdio: "inherit", env }),
  spawn("npx", ["next", mode, "-p", process.env.PORT ?? "3000"], { stdio: "inherit", env }),
];
const stop = () => children.forEach((c) => c.kill());
process.on("SIGINT", stop);
process.on("SIGTERM", stop);
children.forEach((c) => c.on("exit", (code) => { stop(); process.exit(code ?? 0); }));
