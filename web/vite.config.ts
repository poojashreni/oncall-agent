import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const api = "http://127.0.0.1:8090";

export default defineConfig({
  plugins: [react()],
  // The API refuses other origins, so the development server speaks in its name.
  server: { proxy: { "/api": { target: api, changeOrigin: true, headers: { origin: api } } } },
  test: { environment: "happy-dom" },
});
