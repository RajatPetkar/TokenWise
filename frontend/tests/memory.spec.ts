import { expect, test } from "@playwright/test";

test("memory persists across reload, pause, edit, search and delete", async ({
  page,
}, info) => {
  await page.goto("/");
  const memory = page.getByRole("button", { name: "Memory", exact: true });
  const dialog = page.getByRole("dialog");
  await memory.click();
  const toggle = dialog.getByRole("switch");
  await expect(toggle).toBeChecked();
  await dialog.screenshot({ path: info.outputPath("empty.png") });
  await dialog.getByText("Add", { exact: true }).click();
  await dialog
    .getByRole("textbox", { name: "Preference", exact: true })
    .fill("Use short answers");
  await dialog.getByText("Save preference").click();
  await expect(dialog.getByText("Use short answers")).toBeVisible();
  await dialog.getByLabel("Edit preference").click();
  await dialog
    .getByRole("textbox", { name: "Preference", exact: true })
    .fill("Use numbered steps");
  await dialog.getByText("Save preference").click();
  await expect(dialog.getByText("Use numbered steps")).toBeVisible();
  await toggle.click();
  await expect(toggle).not.toBeChecked();
  await page.reload();
  await memory.click();
  await expect(toggle).not.toBeChecked();
  await toggle.click();
  await expect(toggle).toBeChecked();
  await dialog.getByLabel("Search memory").fill("not present");
  await expect(dialog.getByText("No matches")).toBeVisible();
  await dialog.getByLabel("Search memory").fill("");
  await dialog.getByLabel("Delete preference").click();
  await dialog.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(dialog.getByText("No preferences yet")).toBeVisible();
  await page.setViewportSize({ width: 375, height: 740 });
  await dialog.getByRole("button", { name: /Examples/ }).click();
  await dialog.getByText("Add", { exact: true }).click();
  await dialog.getByLabel("Prompt").fill("Write a short follow-up");
  await dialog
    .getByLabel("Answer")
    .fill("Could you send the notes from our meeting?");
  await dialog.getByText("Save example").click();
  await expect(dialog.getByText("Write a short follow-up")).toBeVisible();
  await dialog.screenshot({ path: info.outputPath("example.png") });
  expect(
    await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBeTruthy();
  await dialog.getByLabel("Delete example").click();
  await dialog.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(dialog.getByText("No examples yet")).toBeVisible();
  await dialog.getByText("How memory works").click();
  await expect(dialog.getByText("Connect Ollama")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByLabel("Message", { exact: true })).toBeVisible();
});

test("Auto handles memory in new chats even with Ollama offline", async ({
  page,
}) => {
  await page.goto("/");
  const modes = page.getByRole("group", { name: "Answer mode" });
  await expect(modes.getByText("Auto")).toHaveAttribute("aria-pressed", "true");
  await modes.getByText("Local").click();
  await page.getByRole("button", { name: "New chat", exact: true }).click();
  await expect(modes.getByText("Auto")).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("footer")).toContainText("OpenAI");
  const input = page.getByRole("textbox", { name: "Message", exact: true });
  await input.fill("My name is Sam. I prefer brief replies. Never use emoji.");
  await input.press("Enter");
  await expect(page.getByText("Saved preference + rule")).toBeVisible();
  await page.getByText("Saved preference + rule").click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByText("My name is Sam.", { exact: true }),
  ).toBeVisible();
  await expect(
    dialog.getByText("brief replies.", { exact: true }),
  ).toBeVisible();
  await dialog.getByRole("button", { name: /Rules/ }).click();
  await expect(
    dialog.getByText("Never use emoji.", { exact: true }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await page.keyboard.press("Control+Shift+o");
  await input.fill("What is my name?");
  await input.press("Enter");
  await expect(
    page.getByText("You asked me to call you Sam.", { exact: true }),
  ).toBeVisible();
  await input.fill("Save example: greeting -> Welcome aboard!");
  await input.press("Enter");
  await page.getByText("Saved example", { exact: true }).click();
  await expect(
    dialog.getByText("Welcome aboard!", { exact: true }),
  ).toBeVisible();
});
