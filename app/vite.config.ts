import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Сервер разработки: порт 5173 (его ждёт оболочка). Сборка: app/dist.
// Поддельное ядро включается только режимом `fake` (npm run dev); в обычную сборку оно не попадает.
export default defineConfig(({ mode }) => ({
  plugins: [react()],
  define: { "import.meta.env.VITE_FAKE": JSON.stringify(mode === "fake" ? "1" : "") },
  server: { host: "127.0.0.1", port: 5173, strictPort: true },
  build: { outDir: "dist", target: "es2022", assetsInlineLimit: 0, chunkSizeWarningLimit: 1500 },
  test: { environment: "node", include: ["src/**/*.test.{ts,tsx}"], testTimeout: 20_000 },
}));
