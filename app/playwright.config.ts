// Сквозные тесты окна на настоящей службе: `npm run e2e`. Браузер — установленный Edge (channel msedge), ничего не скачивается.
import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  testMatch: /.*\.spec\.ts/,
  fullyParallel: false,
  workers: 1, // один сервер окна и общий учебный сервер PostgreSQL; порядок важнее скорости
  retries: 0,
  timeout: 120_000,
  globalTimeout: 900_000, // весь набор до 15 минут
  expect: { timeout: 20_000 },
  globalTeardown: "./e2e/global-teardown.ts",
  reporter: [["list"]],
  outputDir: "../.local/e2e/results", // снимки и журналы службы только при падении; в .local, вне репозитория
  use: {
    actionTimeout: 30_000, // не нашли кнопку за полминуты — причина видна сразу, а не после предела всего теста
    channel: "msedge",
    headless: true,
    locale: "ru-RU",
    screenshot: "only-on-failure",
    trace: "off", // трассы записывают вводимый текст, в том числе пароль базы
    video: "off",
    launchOptions: {
      // Окно с адреса 127.0.0.1:5173 (подменяется на свой сервер) подключается к мосту на другом порту loopback;
      // проверка локальной сети Edge такое соединение блокирует.
      args: ["--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests"],
    },
  },
});
