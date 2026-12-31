import { expect, test } from "@playwright/test";

test("review sources, select exact revisions and inspect a training run", async ({
  page,
}, info) => {
  const examples = [
    {
      id: 7,
      source: "Helpful reply",
      chat: "chat-a",
      turn: 31,
      revision: "first",
      model: "gemma3:1b",
      provider: "Ollama",
      task: "explain",
      updated: "2026-01-02 10:00:00",
      prompt: "How do we label a release?",
      content: "Use a semantic version with a v prefix.",
    },
    {
      id: 12,
      source: "Automatic",
      revision: "second",
      updated: "2026-01-02 11:00:00",
      prompt: "How to package?",
      content: "Build it.",
      reason: "Pending approval in Memory",
    },
  ];
  const metrics = [3.4, 2.3, 1.8, 1.9].map((loss, epoch) => ({
    epoch,
    train: { loss, accuracy: 0.25 * (epoch + 1) },
    validation: null,
    examples: [{ id: 7, loss, accuracy: 0.25 * (epoch + 1) }],
  }));
  const run = {
    id: 1,
    created: "2026-01-02 13:00:00",
    base: "gemma3:1b",
    digest: "abc",
    status: "completed",
    stage: "Checkpoint ready",
    tag: "",
    active: 0,
    bytes: 258538,
    best: 2,
    epochs: 3,
    metrics,
    counts: [{ id: 7, promptTokens: 12, answerTokens: 9 }],
    sources: [{ ...examples[0], split: "train" }],
  };
  let trained = false;
  await page.route("**/api/training", (route) =>
    route.fulfill({
      json: {
        base: "gemma3:1b",
        digest: "abc",
        busy: false,
        examples,
        runs: trained ? [run] : [],
      },
    }),
  );
  await page.route("**/api/training/runs", (route) => {
    expect(route.request().headers()["x-tokenwise"]).toBe("1");
    expect(route.request().postDataJSON()).toEqual({
      examples: [{ id: 7, revision: "first" }],
      epochs: 3,
    });
    trained = true;
    return route.fulfill({ status: 202, json: { id: 1 } });
  });
  await page.route("**/api/training/runs/1/activate", (route) => {
    run.tag = "tokenwise-ft-test:latest";
    run.active = 1;
    run.stage = "Installed";
    return route.fulfill({ status: 202, json: { id: 1 } });
  });
  await page.route("**/api/training/runs/1/compare", (route) =>
    route.fulfill({
      json: {
        base: { text: "Use a version number." },
        trained: { text: "Start with v." },
      },
    }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Training", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByRole("button", { name: "Start training" }),
  ).toBeDisabled();
  await expect(dialog.getByLabel("Use example 12")).toBeDisabled();
  await dialog.getByText("How do we label a release?", { exact: true }).click();
  await expect(dialog.getByText(/semantic version/)).toBeVisible();
  await expect(dialog.getByText(/source chat/)).toBeVisible();
  await dialog.getByLabel("Use example 7").check();
  await dialog.getByLabel("Epochs").selectOption("3");
  await dialog.screenshot({ path: info.outputPath("dataset.png") });
  await dialog.getByRole("button", { name: "Start training" }).click();
  await expect(dialog.getByText("Best epoch 2")).toBeVisible();
  await expect(dialog.getByText("Use for Local chats")).toBeEnabled();
  await dialog.getByText("How do we label a release?", { exact: true }).click();
  await expect(dialog.getByText(/Loss 3.4000/)).toBeVisible();
  await dialog.screenshot({ path: info.outputPath("metrics.png") });
  page.once("dialog", async (d) => d.accept());
  await dialog.getByText("Use for Local chats").click();
  await dialog.getByText("Compare the original and trained model").click();
  await dialog.getByLabel("Comparison prompt").fill("Label a version.");
  await dialog.getByText("Compare answers").click();
  await expect(dialog.getByText(/Start with v/)).toBeVisible();
  await page.setViewportSize({ width: 360, height: 720 });
  expect(
    await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBeTruthy();
});

test("a new project can add an example without starting training", async ({
  page,
  request,
}) => {
  const result = await request.post("/api/projects", {
    headers: { "X-TokenWise": "1" },
    data: { name: "Training UI test" },
  });
  const project = await result.json();
  try {
    await page.goto("/");
    await page.getByTitle("Projects", { exact: true }).click();
    await page.getByText("Training UI test", { exact: true }).click();
    await page.getByRole("button", { name: "Training", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByText("+ Add example").click();
    await dialog
      .getByLabel("Prompt", { exact: true })
      .fill("How to label a release?");
    await dialog
      .getByLabel("Target answer", { exact: true })
      .fill("Use a v prefix.");
    await dialog.getByText("Save example").click();
    await expect(dialog.getByRole("checkbox")).not.toBeChecked();
    await expect(dialog.getByText("Runs (0)")).toBeVisible();
  } finally {
    await request.delete("/api/projects/" + project.id, {
      headers: { "X-TokenWise": "1" },
    });
  }
});
