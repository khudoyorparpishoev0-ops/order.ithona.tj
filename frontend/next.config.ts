import type { NextConfig } from "next";
import createNextIntlPlugin from "next-intl/plugin";

const withNextIntl = createNextIntlPlugin("./src/i18n/request.ts");

// Запросы браузера идут на /api/v1 того же источника (cookie-сессия, CSRF); их проксирует
// src/app/api/v1/[...path]/route.ts. Mock-сервер — отдельный процесс вне сборки (см. mock/).

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "same-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
];

const config: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  // STAGING/PRODUCTION: исходные карты в браузер не отдаются (явно, чтобы смена значения по умолчанию не прошла незаметно).
  productionBrowserSourceMaps: false,
  async headers() {
    return [
      { source: "/:path*", headers: securityHeaders },
      // Страницы с финансовыми данными не кешируются; статические ресурсы сборки — кешируются.
      { source: "/((?!_next/static|_next/image).*)", headers: [{ key: "Cache-Control", value: "no-store" }] },
    ];
  },
};

export default withNextIntl(config);
