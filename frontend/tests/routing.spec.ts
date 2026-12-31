import { test, expect } from "@playwright/test";

test("Auto discloses cloud, runs checks and explains the route", async ({
  page,
}, info) => {
  await page.route("**/api/routing/evaluate/math", async (route) => {
    const r = await (await page.request.get("/api/routing")).json();
    Object.assign(
      r.tasks.find((t: { id: string }) => t.id === "math"),
      { passed: true, detail: "2 of 2 checks passed" },
    );
    await route.fulfill({ json: r });
  });
  await page.route("**/v1/chat/completions", async (route) => {
    const data = route.request().postDataJSON();
    expect(data.model).toBe("auto");
    expect(data.expected_provider).toBe("openai");
    const parts = [
      { choices: [{ delta: { content: "4" } }] },
      {
        choices: [{ delta: {} }],
        tokenwise: {
          id: 11,
          model: "test-model",
          requestedMode: "auto",
          mode: "local",
          cost: 0,
          usage: { total_tokens: 6 },
          reason: "Auto · Arithmetic · Local checks passed",
          elapsedMs: 252,
        },
      },
    ];
    await route.fulfill({
      contentType: "text/event-stream",
      body:
        parts.map((p) => "data: " + JSON.stringify(p) + "\n\n").join("") +
        "data: [DONE]\n\n",
    });
  });
  await page.goto("/");
  const mode = page.getByRole("group", { name: "Answer mode" });
  await expect(mode.getByText("Auto")).toHaveAttribute("aria-pressed", "true");
  await mode.getByText("Auto").click();
  await expect(page.locator("footer")).toContainText(
    "may send this conversation to OpenAI",
  );
  await page.getByTitle("Configure Auto routing").click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Test Arithmetic").click();
  await expect(dialog.getByText("2 of 2 checks passed")).toBeVisible();
  await dialog.screenshot({ path: info.outputPath("settings.png") });
  await dialog.getByLabel("Strictness").selectOption("strict");
  await dialog.getByLabel("Local time limit").selectOption("5");
  await dialog.getByText("Save changes").click();
  await expect(dialog.getByText("Routing settings saved.")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByLabel("Message", { exact: true }).fill("2+2");
  await page.getByLabel("Send message").click();
  await expect(
    page.getByText(/Auto · Arithmetic · Local checks passed/),
  ).toContainText("0.25 s");
  await page.setViewportSize({ width: 350, height: 720 });
  await page.screenshot({ path: info.outputPath("mobile.png") });
  expect(
    await page
      .locator("header")
      .evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBeTruthy();
});

test("Auto previews a draft without generating and clears stale decisions", async ({
  page,
}) => {
  let generations = 0;
  await page.route("**/v1/chat/completions", (route) => {
    generations++;
    return route.abort();
  });
  await page.setViewportSize({ width: 350, height: 720 });
  await page.goto("/");
  await page
    .getByRole("group", { name: "Answer mode" })
    .getByText("Auto")
    .click();
  const input = page.getByLabel("Message", { exact: true });
  await input.fill("What is the latest news?");
  await page.getByRole("button", { name: "Preview route" }).click();
  await expect(page.locator(".route-preview")).toContainText(
    "Time-sensitive request",
  );
  await expect(page.locator(".route-preview strong")).toHaveText("Cloud");
  expect(
    await page
      .locator(".composer")
      .evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBeTruthy();
  await input.fill("What is 2+2?");
  await expect(page.locator(".route-preview strong")).toHaveCount(0);
  await page.getByRole("button", { name: "Preview route" }).click();
  await expect(page.locator(".route-preview")).toContainText("Arithmetic");
  await page
    .getByRole("group", { name: "Answer mode" })
    .getByText("Local")
    .click();
  await expect(page.locator(".route-preview")).toHaveCount(0);
  expect(generations).toBe(0);
});
