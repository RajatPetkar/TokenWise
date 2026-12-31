import { expect, test } from "@playwright/test";

test("project learning settings persist and stay in scope", async ({
  page,
  request,
}, info) => {
  const headers = { "X-TokenWise": "1" };
  const project = await (
    await request.post("/api/projects", {
      headers,
      data: { name: "Learning settings test" },
    })
  ).json();
  try {
    await page.goto("/");
    await page.getByTitle("Projects", { exact: true }).click();
    await page.getByText("Learning settings test", { exact: true }).click();
    await page.getByRole("button", { name: "Learning", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Learning" });
    await expect(dialog.getByText("Skills by task")).toBeVisible();
    await dialog.screenshot({ path: info.outputPath("overview.png") });
    await dialog
      .getByRole("button", { name: "Shadow mode", exact: true })
      .click();
    const toggle = dialog.getByRole("switch", { name: "Shadow mode" });
    await expect(toggle).not.toBeChecked();
    await toggle.click();
    await expect(toggle).toBeChecked();
    await dialog.getByRole("button", { name: /Review queue/ }).click();
    const discover = dialog.getByRole("switch", {
      name: "Discover cloud examples",
    });
    await expect(discover).toBeChecked();
    await discover.click();
    await expect(discover).not.toBeChecked();
    expect(
      await (
        await request.get("/api/learning?project_id=" + project.id)
      ).json(),
    ).toMatchObject({ shadow: true, discover: false });
    expect(await (await request.get("/api/learning")).json()).toMatchObject({
      shadow: false,
      discover: true,
    });
  } finally {
    await request.delete("/api/projects/" + project.id, { headers });
  }
});

test("inspect evidence, compare, vote and preselect an approved revision", async ({
  page,
}, info) => {
  const item = {
    id: 42,
    turn: 80,
    chat: "abc",
    task: "math",
    answer: "25",
    prompt: "12 + 13",
    provider: "OpenAI",
    model: "teacher",
    cloudMs: 410,
    state: "done",
    local_model: "gemma3:1b",
    local_answer: "24",
    elapsed: 201,
    created: "2026-01-01 00:00:00",
    note: "Arithmetic check failed",
    reason: "Arithmetic check failed",
    decision: "review",
    priority: 95,
    vote: "",
    memory: 18,
    revision: "r1",
  };
  const data = {
    enabled: true,
    discover: true,
    shadow: true,
    model: "gemma3:1b",
    items: [item],
    skills: [
      {
        id: "math",
        name: "Arithmetic",
        checks: "Passed",
        local: 12,
        cloud: 4,
        positive: 3,
        negative: 2,
        queue: 1,
        gaps: 1,
        fallback: 2,
        comparable: 0,
        unjudged: 0,
        changes: { validation: { run: 2, count: 4, before: 2, after: 1.5 } },
      },
    ],
  };
  await page.route("**/api/learning", (r) => r.fulfill({ json: data }));
  await page.route("**/api/learning/reviews/42", (r) => {
    expect(r.request().headers()["x-tokenwise"]).toBe("1");
    const action = r.request().postDataJSON().action;
    if (action === "approve") {
      item.decision = "approved";
      data.skills[0].queue = 0;
    } else {
      item.vote = action;
      item.reason = "You preferred the cloud answer";
    }
    return r.fulfill({ json: { ok: true } });
  });
  await page.route("**/api/training", (r) =>
    r.fulfill({
      json: {
        base: "gemma3:1b",
        digest: "abc",
        busy: false,
        runs: [],
        examples: [
          {
            id: 18,
            prompt: item.prompt,
            content: item.answer,
            source: "Approved in Learning",
            revision: "r1",
            updated: item.created,
          },
        ],
      },
    }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Learning", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("2.00 → 1.50")).toBeVisible();
  await dialog.getByRole("button", { name: "View comparisons" }).click();
  await dialog.locator("summary").click();
  await expect(dialog.getByText("24", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Cloud wins" }).click();
  await expect(
    dialog.getByRole("button", { name: "Cloud wins" }),
  ).toHaveAttribute("aria-pressed", "true");
  await dialog.screenshot({ path: info.outputPath("shadow.png") });
  await page.setViewportSize({ width: 360, height: 720 });
  expect(
    await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth),
  ).toBeTruthy();
  await dialog.getByRole("button", { name: /Review queue/ }).click();
  await expect(dialog.locator("summary")).toContainText(
    "You preferred the cloud answer",
  );
  await dialog.locator("summary").click();
  await dialog.getByRole("button", { name: "Approve example" }).click();
  await expect(dialog.getByText("No examples in this view")).toBeVisible();
  await dialog.getByLabel("Review status").selectOption("approved");
  await dialog.getByRole("button", { name: "Review 1 in Training" }).click();
  await expect(dialog.getByLabel("Use example 18")).toBeChecked();
  await expect(
    dialog.getByRole("button", { name: "Start training" }),
  ).toBeEnabled();
});
