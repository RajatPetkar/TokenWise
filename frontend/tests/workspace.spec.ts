import { test, expect } from "@playwright/test";

test("project switch, project memory, and scoped drafts", async ({
  page,
}, info) => {
  await page.goto("/");
  const input = page.getByRole("textbox", { name: "Message", exact: true });
  await input.fill("Personal draft");
  await page.getByTitle("Projects", { exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByText("New project").click();
  await dialog.getByLabel("Project name").fill("Studio");
  await dialog.getByLabel("Project instructions").fill("Use short paragraphs.");
  await expect(dialog.getByRole("checkbox")).not.toBeChecked();
  await dialog.getByText("Save project").click();
  await expect(page.locator(".project-tag")).toContainText("Studio");
  await expect(input).toHaveValue("");
  await page.getByRole("button", { name: "Cloud", exact: true }).click();
  await expect(page.locator(".project-sharing")).toContainText(
    "local answers only",
  );
  await input.fill("Studio draft");
  await page.getByRole("button", { name: "Memory", exact: true }).click();
  await expect(dialog.locator(".scope-label")).toHaveText("Studio");
  await page.keyboard.press("Escape");
  await page.getByTitle("Projects", { exact: true }).click();
  await dialog.getByText("Personal", { exact: true }).click();
  await expect(input).toHaveValue("Personal draft");
  await page.keyboard.press("Control+k");
  const search = page.getByRole("combobox");
  await search.fill("Switch to Studio");
  await search.press("Enter");
  await expect(input).toHaveValue("Studio draft");
  await page.setViewportSize({ width: 360, height: 720 });
  await page.locator(".project-tag").click();
  await dialog.getByLabel("Edit Studio").click();
  await expect(dialog.getByLabel("Project instructions")).toHaveValue(
    "Use short paragraphs.",
  );
  await dialog.screenshot({ path: info.outputPath("edit.png") });
  await dialog.getByLabel("Delete project").click();
  await dialog.getByText("Confirm delete").click();
  await expect(input).toHaveValue("Personal draft");
});

test("custom slash command saves, expands, and works with files", async ({
  page,
}, info) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Templates", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByText("New template").click();
  await dialog.getByLabel("Template name").fill("Review code");
  await dialog.getByLabel("Slash command").fill("review");
  await dialog
    .getByLabel("Prompt", { exact: true })
    .fill("Check this {{input}} carefully");
  await dialog.getByText("Save template").click();
  await expect(dialog.getByText("/review")).toBeVisible();
  await page.reload();
  const input = page.getByRole("textbox", { name: "Message", exact: true });
  await expect(page.getByTitle("Configure Auto routing")).toBeVisible();
  await input.fill("/re");
  await expect(page.getByRole("option", { name: /review/ })).toBeVisible();
  await input.press("Enter");
  await input.pressSequentially("file");
  await expect(input).toHaveValue("Check this file carefully");
  await page.locator("input[type=file]").setInputFiles({
    name: "demo.py",
    mimeType: "text/plain",
    buffer: Buffer.from("print(3)"),
  });
  await expect(input).toHaveValue(/print\(3\)/);
  await page.setViewportSize({ width: 360, height: 720 });
  await input.fill("/");
  await page.screenshot({ path: info.outputPath("slash.png") });
  await input.press("ArrowDown");
  await input.press("Tab");
  await expect(input).toHaveValue(/Explain the following/);
  let sent = "";
  await page.route("**/v1/chat/completions", (route) => {
    sent = route.request().postDataJSON().messages[0].content;
    return route.fulfill({
      status: 502,
      json: { error: { message: "Test offline" } },
    });
  });
  await input.fill("/review output");
  await input.press("Enter");
  await expect(page.getByRole("alert")).toContainText("Test offline");
  expect(sent).toBe("Check this output carefully");
  await expect(input).toHaveValue("/review output");
  await page.getByLabel("Toggle sidebar").click();
  await page.getByRole("button", { name: "Templates", exact: true }).click();
  await dialog.getByLabel("Edit Review code").click();
  await dialog.getByLabel("Delete template").click();
  await dialog.getByText("Confirm delete").click();
  await expect(dialog.getByText("New template")).toBeVisible();
  await expect(dialog.getByText("/review")).toHaveCount(0);
});

test("palette finds replies and opens the matched turn", async ({
  page,
}, info) => {
  await page.route("**/api/search?*", (route) =>
    route.fulfill({
      json: [
        {
          id: "chat-a",
          turn: 7,
          title: "Original question",
          snippet: "A hidden match",
          project_id: null,
        },
      ],
    }),
  );
  await page.route("**/api/chats/chat-a", (route) =>
    route.fulfill({
      json: [
        {
          id: 7,
          prompt: "Later question",
          answer: "A hidden match",
          meta: {
            mode: "local",
            model: "demo",
            reason: "Local",
            usage: null,
            cost: 0,
          },
        },
      ],
    }),
  );
  await page.goto("/");
  await expect(page.getByTitle("Configure Auto routing")).toBeVisible();
  await page.keyboard.press("Control+k");
  await expect(page.getByRole("combobox")).toBeFocused();
  await page.getByRole("combobox").fill("hidden match");
  await expect(
    page.getByRole("option", { name: /Original question/ }),
  ).toBeVisible();
  await page
    .getByRole("dialog")
    .screenshot({ path: info.outputPath("palette.png") });
  await page.keyboard.press("Enter");
  await expect(page.locator("#turn-7")).toContainText("A hidden match");
  await expect(page.locator("#turn-7")).toHaveClass(/search-match/);
});
