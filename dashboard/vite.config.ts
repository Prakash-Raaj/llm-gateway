import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Dev server forwards /admin to the gateway, so the browser sees one origin (no CORS needed)
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/admin": process.env.GATEWAY_URL ?? "http://localhost:8000" },
  },
  test: { environment: "jsdom" },
});
