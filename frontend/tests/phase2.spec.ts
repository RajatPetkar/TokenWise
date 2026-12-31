import { expect, test } from "@playwright/test";

test("connections handles setup, saves prices and tests cloud access", async ({
  page,
}, info) => {
  let installed = false,
    downloaded = false;
  const actions: string[] = [];
  await page.route("**/api/ollama/library?**", (route) =>
    route.fulfill({
      json: {
        models: [
          {
            name: "qwen2.5:7b",
            size: "4.7 GB",
            bytes: 4700000000,
            default: true,
          },
        ],
        more: false,
      },
    }),
  );
  await page.route("**/api/ollama", async (route) => {
    if (route.request().method() === "POST") {
      const { action } = route.request().postDataJSON();
      actions.push(action);
      if (action === "install") installed = true;
      if (action === "pull") downloaded = true;
    }
    await route.fulfill({
      json: {
        installed,
        connected: installed,
        supported: true,
        busy: false,
        message: "",
        models: downloaded ? ["qwen2.5:7b"] : [],
      },
    });
  });
  await page.route("**/api/cloud/models", (route) =>
    route.fulfill({ json: { models: ["gpt-4.1-mini"] } }),
  );
  await page.route("**/api/cloud/test", (route) =>
    route.fulfill({ json: { message: "Test succeeded" } }),
  );
  await page.route("**/api/config", async (route) => {
    if (route.request().method() !== "PUT") return route.continue();
    const { inputPrice, outputPrice, local, cloud } = route
      .request()
      .postDataJSON();
    expect([inputPrice, outputPrice]).toEqual([0.4, 1.6]);
    const config = await (await page.request.get("/api/config")).json();
    return route.fulfill({
      json: { ...config, inputPrice, outputPrice, local, cloud, hasKey: true },
    });
  });
  await page.goto("/");
  await page
    .locator("aside")
    .getByRole("button", { name: "Connections", exact: true })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Not installed")).toBeVisible();
  await dialog.screenshot({ path: info.outputPath("ollama.png") });
  await dialog.getByText("Install and connect").click();
  await dialog
    .getByRole("button", { name: "Download qwen2.5:7b · 4.7 GB" })
    .click();
  await expect(dialog.getByText("Ready for local chat")).toBeVisible();
  expect(actions).toEqual(["install", "pull"]);
  await dialog.getByRole("button", { name: "Cloud" }).click();
  await dialog.getByText(/Use standard rates/).click();
  await dialog.getByText("Save & test").click();
  await expect(dialog.getByText("Test succeeded")).toBeVisible();
  await page.setViewportSize({ width: 360, height: 700 });
  await dialog.screenshot({ path: info.outputPath("cloud.png") });
  expect(
    await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBeTruthy();
});

test("empty savings and measured trend", async ({ page }, info) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Savings", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByText("No completed replies this week"),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await page.route("**/api/savings", (route) =>
    route.fulfill({
      json: {
        replies: 8,
        local: 6,
        localTasks: 6,
        fallback: 1,
        failed: 0,
        missing: 0,
        unpriced: 0,
        tokens: 45600,
        usd: 0.048,
        trend: [0, 1, 0, 1, 2, 1, 3].map((replies, i) => ({
          day: "2026-12-2" + i,
          replies,
          usd: replies * 0.006,
          tokens: replies * 5700,
        })),
      },
    }),
  );
  await page.getByTitle("View savings").click();
  await expect(dialog.getByText("75%")).toBeVisible();
  await expect(dialog.getByText("16.7%")).toBeVisible();
  await dialog.getByRole("button", { name: "USD" }).click();
  await dialog.screenshot({ path: info.outputPath("trend.png") });
  await page.setViewportSize({ width: 360, height: 740 });
  await dialog.screenshot({ path: info.outputPath("trend-mobile.png") });
  expect(
    await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBeTruthy();
});
