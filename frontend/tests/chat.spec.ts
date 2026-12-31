import { expect, test } from "@playwright/test";

test("desktop, offline recovery, search and mobile theme", async ({
  page,
}, info) => {
  await page.goto("/");
  await page
    .getByRole("group", { name: "Answer mode" })
    .getByText("Local")
    .click();
  const input = page.getByRole("textbox", { name: "Message" });
  await expect(page.getByText("qwen2.5:7b")).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(550);
  await page.screenshot({ path: info.outputPath("desktop.png") });
  await page.getByText("Fix code").click();
  await input.press("Enter");
  await expect(page.getByRole("alert")).toContainText("Connections");
  await expect(input).toHaveValue(/Find and fix/);
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.setViewportSize({ width: 375, height: 760 });
  await page.reload();
  await page.getByLabel("Toggle sidebar").click();
  await page.getByText("Light mode").click();
  await page.getByLabel("Hide sidebar").click();
  await page.getByRole("button", { name: "Cloud", exact: true }).click();
  await expect(page.locator("footer")).toContainText("OpenAI");
  await page.waitForTimeout(600);
  await page.screenshot({ path: info.outputPath("mobile.png") });
  expect(
    await page
      .locator("main")
      .evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBeTruthy();
});

test("stream rendering and explicit cloud retry", async ({ page }) => {
  const modes: string[] = [];
  await page.route("**/v1/chat/completions", async (route) => {
    const { model } = route.request().postDataJSON();
    modes.push(model);
    const tokenwise = {
      mode: model,
      id: modes.length,
      model: "test-model",
      usage: { total_tokens: 12 },
      cost: 0,
      reason: "test",
    };
    const body =
      [
        { choices: [{ delta: { content: "**Hello**" } }] },
        {
          choices: [
            {
              delta: {
                content: "\\n\\n```python\\nprint(1)\\n```".replaceAll(
                  "\\n",
                  "\n",
                ),
              },
            },
          ],
        },
        { choices: [{ delta: {} }], tokenwise },
      ]
        .map((e) => "data: " + JSON.stringify(e) + "\n\n")
        .join("") + "data: [DONE]\n\n";
    await route.fulfill({ contentType: "text/event-stream", body });
  });
  await page.goto("/");
  await page
    .getByRole("group", { name: "Answer mode" })
    .getByText("Local")
    .click();
  await page.getByLabel("Message", { exact: true }).fill("say hello");
  await page.getByLabel("Send message").click();
  await expect(page.locator(".markdown strong")).toHaveText("Hello");
  await expect(page.locator("pre code.hljs")).toBeVisible();
  await page.getByText("Ask cloud instead").click();
  await expect(page.getByText(/12 tokens/)).toHaveCount(2);
  expect(modes).toEqual(["local", "cloud"]);
});
