import { tmpdir } from "node:os";
import { join } from "node:path";
import { mkdtempSync } from "node:fs";
import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./tests",
  use: { baseURL: "http://127.0.0.1:8124" },
  webServer: {
    command: "rtk uv run uvicorn app.main:app --port 8124",
    cwd: "../backend",
    env: {
      OLLAMA_MODEL: "qwen2.5:7b",
      DATABASE: join(
        mkdtempSync(join(tmpdir(), "tokenwise-browser-")),
        "test.sqlite3",
      ),
      OLLAMA_BASE_URL: "http://127.0.0.1:1",
      CLOUD_PROVIDER: "openai",
      OPENAI_MODEL: "gpt-4.1-mini",
      OPENAI_API_KEY: "test-only",
    },
    url: "http://127.0.0.1:8124/api/config",
    timeout: 15000,
  },
});
