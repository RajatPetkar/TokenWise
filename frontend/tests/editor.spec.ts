import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

test("editor sidebar renders small screens, streams safe text and reviews a change", async ({
  page,
}, info) => {
  const dir = join(process.cwd(), "../extension/media");
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.setViewportSize({ width: 300, height: 700 });
  await page.addInitScript(() => {
    const g = window as any;
    g.messages = [];
    g.acquireVsCodeApi = () => ({
      postMessage: (m: unknown) => g.messages.push(m),
    });
  });
  await page.route("**/panel.*", async (route) => {
    const name = route.request().url().split("/").pop()!;
    if (name === "panel.html") {
      const html = readFileSync(join(dir, name), "utf8")
        .replaceAll("{{nonce}}", "abc123")
        .replaceAll("{{origin}}", "'self'")
        .replaceAll("{{media}}", "http://127.0.0.1:8124");
      return route.fulfill({ contentType: "text/html", body: html });
    }
    if (name === "panel.css")
      return route.fulfill({
        contentType: "text/css",
        body:
          ":root{--vscode-editor-background:#191c21;--vscode-widget-border:#363b42;--vscode-descriptionForeground:#aab2b9;--vscode-foreground:#f2f4f6;background:#14171b;font:13px system-ui}" +
          readFileSync(join(dir, name), "utf8"),
      });
    return route.fulfill({ path: join(dir, name) });
  });
  await page.goto("/panel.html");

  const post = (type: string, data: object = {}) =>
    page.evaluate((m) => window.postMessage(m, "*"), { type, ...data });
  const state = {
    mode: "auto",
    name: "Test project",
    savings: "—",
    turns: [],
    editable: [],
    inline: false,
    busy: false,
  };
  await post("state", state);
  await expect(page.getByText("What are you working on?")).toBeVisible();
  await page.getByText("Fix selection").click();
  await post("draft", { action: "fix" });
  await expect(page.getByLabel("Message")).toHaveValue(
    "Fix the selected code.",
  );
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await post("begin", { prompt: "Fix the selected code." });
  await post("delta", { part: "<img src=x>unsafe" });
  await expect(page.locator("img")).toHaveCount(0);
  const code = "def double(x):\n    return 2*x";
  await post("sent");
  await post("state", {
    ...state,
    editable: [3],
    turns: [
      {
        id: 3,
        prompt: "Fix the selected code.",
        answer: "```python\n" + code + "\n```",
        meta: { model: "Demo", reason: "Auto · Python fixes" },
      },
    ],
  });
  await page.getByText("Review edit").click();
  await expect(page.getByLabel("Replacement code")).toHaveValue(code);
  await page.getByLabel("Replacement code").fill("return 42");
  await page.getByText("Apply edit").click();
  const messages = await page.evaluate(() => (window as any).messages);
  expect(messages).toContainEqual({ type: "attach", action: "fix" });
  expect(messages).toContainEqual({ type: "apply", id: 3, text: "return 42" });
  expect(
    await page.evaluate(() => document.body.scrollWidth <= innerWidth),
  ).toBeTruthy();
  expect(errors).toEqual([]);
  await page.screenshot({ path: info.outputPath("sidebar.png") });
});
