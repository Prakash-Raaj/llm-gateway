import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Dev server forwards /admin to the gateway, so the browser sees one origin (no CORS needed)
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/admin": process.env.GATEWAY_URL ?? "http://localhost:8000" },
  },
  // Libraries in their own chunks: they change less often than app code, so browsers keep them cached
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            { name: "react", test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/, priority: 2 },
            { name: "charts", test: /node_modules[\\/]/, priority: 1 }, // Recharts and its d3 / redux dependencies
          ],
        },
      },
    },
  },
  test: { environment: "jsdom" },
});
