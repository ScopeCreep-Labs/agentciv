import { defineConfig } from "vitest/config";

// One runner for every frontend test. Plain modules run under Node; a test
// file that needs a document says so at its top with @vitest-environment jsdom.
export default defineConfig({
  test: {
    include: ["src/**/*.test.{ts,tsx}"],
    environment: "node",
  },
});
