import { test, expect } from "@playwright/test";
test("local downloads show sizes, pagination, search, and installed state", async ({
  page,
}, info) => {
  const installed = ["chat:1b"];
  let pulled = "";
  await page.route("**/api/ollama", (route) => {
    if (route.request().method() === "POST") {
      pulled = route.request().postDataJSON().model;
      installed.push(pulled);
    }
    return route.fulfill({
      json: {
        installed: true,
        connected: true,
        busy: false,
        models: [...installed, "vector:latest"],
        chatModels: installed,
      },
    });
  });
  await page.route("**/api/ollama/library?**", (route) => {
    const params = new URL(route.request().url()).searchParams;
    const page2 = params.get("page") === "1";
    const models = page2
      ? [{ name: "other:7b", size: "4 GB", bytes: 4000000000 }]
      : [
          { name: "chat:1b", size: "750 MB", bytes: 750000000 },
          { name: "small:2b", size: "980 MB", bytes: 980000000 },
          { name: "large:7b", size: "4.7 GB", bytes: 4700000000 },
        ];
    return route.fulfill({
      json: {
        models: models.filter((m) => m.name.includes(params.get("q") || "")),
        more: !page2,
      },
    });
  });
  await page.goto("/");
  await page.locator("aside").getByText("Connections").click();
  const panel = page.getByRole("dialog");
  await expect(panel.getByText("750 MB")).toBeVisible();
  await expect(panel.getByText("Installed", { exact: true })).toBeVisible();
  await expect(panel.getByText("4.7 GB")).toBeVisible();
  await panel.getByText("Next").click();
  await expect(panel.getByText("other:7b")).toBeVisible();
  await panel.getByText("Previous").click();
  await panel.getByLabel("Maximum download size").selectOption("1");
  await expect(panel.getByText("980 MB")).toBeVisible();
  await expect(panel.getByText("4.7 GB")).toHaveCount(0);
  await page.setViewportSize({ width: 360, height: 740 });
  await panel.screenshot({ path: info.outputPath("mobile.png") });
  expect(
    await panel.evaluate((e) => e.scrollWidth <= e.clientWidth),
  ).toBeTruthy();
  await panel.getByLabel("Search Ollama models").fill("small");
  await expect(panel.getByText("750 MB")).toHaveCount(0);
  await panel.getByRole("button", { name: /Download small/ }).click();
  await expect(panel.getByText("Ready for local chat")).toBeVisible();
  expect(pulled).toBe("small:2b");
  await expect(panel.getByLabel("Installed chat models")).toHaveValue(pulled);
  await expect(panel.getByText("Save changes")).toBeEnabled();
});
