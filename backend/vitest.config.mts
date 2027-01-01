import { defineConfig } from "vitest/config"

export default defineConfig({
  test: {
    environment: "node",
    include: ["tests/**/*.test.ts"],
    env: {
      // The application schema only accepts development or production.
      NODE_ENV: "development",
      MONGODB_URI: "mongodb://127.0.0.1:27017/pfe-manager-test",
      JWT_SECRET: "test-secret-at-least-32-characters-long",
    },
    coverage: {
      provider: "v8",
      reporter: ["text", "lcov", "json-summary"],
      reportsDirectory: "coverage",
      thresholds: {
        lines: 30,
        statements: 30,
        functions: 30,
        branches: 20,
        "src/services/task.service.ts": { lines: 70 },
        "src/services/meeting.service.ts": { lines: 70 },
        "src/services/htmlReport.service.ts": { lines: 55 },
      },
      include: ["src/**/*.ts"],
      exclude: [
        "src/server.ts",
        "src/**/*.d.ts",
        "src/swagger/**",
        "src/types/**",
        "src/util/seed.ts",
      ],
    },
  },
})
