import { test, expect } from "@playwright/test";

test("live provider selector refreshes and switches safely", async ({
  page,
}, info) => {
  let requests = 0;
  await page.clock.install();
  await page.route("**/api/cloud/models", (route) => {
    const { provider, key } = route.request().postDataJSON();
    if (provider === "openai")
      return route.fulfill({ json: { models: ["gpt-4.1-mini"] } });
    expect(provider).toBe("gemini");
    if (key) expect(key).toBe("preview-test-key");
    requests++;
    return route.fulfill({
      json: {
        models: requests === 1 ? ["chat-alpha"] : ["chat-alpha", "chat-beta"],
      },
    });
  });
  await page.route("**/api/config", async (route) => {
    if (route.request().method() === "GET") return route.continue();
    const data = route.request().postDataJSON();
    expect(data.cloud).toBe("chat-beta");
    expect(data.provider).toBe("gemini");
    const current = await (await page.request.get("/api/config")).json();
    const profile = current.providers.find(
      (p: { id: string }) => p.id === "gemini",
    );
    Object.assign(profile, { cloud: data.cloud, hasKey: true });
    await route.fulfill({
      json: { ...current, ...profile, provider: profile.id },
    });
  });
  await page.goto("/");
  await page.locator("aside").getByText("Connections").click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Cloud", exact: true }).click();
  const provider = dialog.getByLabel("Cloud provider");
  await expect(provider.locator("option")).toHaveCount(5);
  await provider.selectOption("gemini");
  await dialog.getByLabel("API key").fill("preview-test-key");
  await dialog.getByText("Load models", { exact: true }).click();
  const model = dialog.getByLabel("Cloud model");
  await model.selectOption("chat-alpha");
  await page.clock.fastForward(301000);
  await expect(model.locator("option")).toHaveCount(3);
  await expect(model).toHaveValue("chat-alpha");
  await model.selectOption("chat-beta");
  await dialog.getByText("Use provider").click();
  await expect(dialog.getByText("Changes saved.")).toBeVisible();
  await expect(dialog.getByLabel("API key")).toHaveValue("");
  await dialog.screenshot({ path: info.outputPath("providers.png") });
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Cloud", exact: true }).click();
  await expect(page.locator("footer")).toContainText("Google Gemini");
  await expect(page.getByText("chat-beta")).toBeVisible();
});
