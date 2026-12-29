import { expect, type Page, test } from "@playwright/test";

const timeline = (page: Page) => page.getByTestId("timeline");
const resident = (page: Page) => timeline(page).locator('.pg[data-state="resident"]');

async function open(page: Page): Promise<number> {
  await page.goto("/");
  await expect(timeline(page)).toHaveAttribute("data-step", /\d+/);
  return Number(await timeline(page).getAttribute("data-step"));
}

test("scrubbing changes what is in context", async ({ page }) => {
  await open(page);
  await page.getByTestId("step").fill("5");
  await expect(timeline(page)).toHaveAttribute("data-step", "5");
  const early = await resident(page).count();
  await expect(page.getByTestId("context-list").locator("li")).toHaveCount(early);
  await page.getByTestId("step").fill("600");
  await expect(page.getByTestId("context-list").locator("li")).toHaveCount(await resident(page).count());
  expect(await resident(page).count()).toBeGreaterThan(early);
  await expect(page.getByTestId("context-size")).toContainText("of 400 tokens");
});

test("the fault button jumps to a fault and marks what it fetched", async ({ page }) => {
  await open(page);
  await page.getByTestId("next-fault").click();
  await expect(page.getByTestId("step-status")).toContainText(/page fault/i);
  expect(await timeline(page).locator(".halo").count()).toBeGreaterThan(2);
  expect(await page.getByTestId("context-list").locator("li.new").count()).toBeGreaterThan(2);
});

test("sleep compacts an epoch", async ({ page }) => {
  await open(page);
  await page.getByTestId("step").fill("240");
  await expect(timeline(page).locator(".band.slept")).toHaveCount(0);
  await page.getByTestId("next-sleep").click();
  await expect(page.getByTestId("step-status")).toContainText("epoch 0 was compacted");
  await expect(timeline(page).locator(".band.slept")).toHaveCount(1);
  expect(await timeline(page).locator('.pg.summary:not([data-state="unborn"])').count()).toBeGreaterThan(0);
});

test("the fork shows its own pages", async ({ page }) => {
  await open(page);
  await page.getByTestId("agent").selectOption("scout");
  await page.getByTestId("step").fill("120");
  expect(await timeline(page).locator('.pg.scout[data-state="resident"]').count()).toBeGreaterThan(5);
});

test("play advances and pauses", async ({ page }) => {
  const start = await open(page);
  await page.getByTestId("play").click();
  await expect(timeline(page)).not.toHaveAttribute("data-step", String(start));
  await page.getByTestId("play").click();
  await expect(page.getByTestId("play")).toHaveText("Play");
});

test("the results can be drawn against tokens loaded", async ({ page }) => {
  await page.goto("/");
  const chart = page.getByTestId("pareto").locator("svg");
  await expect(chart).toHaveAttribute("aria-label", /context budget/);
  await page.getByTestId("axis").selectOption("loaded");
  await page.getByTestId("workload").selectOption("tracker");
  await expect(chart).toHaveAttribute("aria-label", /Project tracker.*tokens loaded/);
});
