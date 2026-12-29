import { expect, test } from "@playwright/test";

test("the two memories stand side by side, and a missing fact changes a belief", async ({ page }) => {
  await page.goto("/");
  const section = page.getByTestId("whatif");
  await expect(section).toHaveAttribute("data-scenario", "correction");
  const [original, fork] = [section.locator("figure").nth(0), section.locator("figure").nth(1)];
  await expect(original.locator('[data-look="left"]')).toHaveCount(1);
  await expect(fork.locator('[data-look="left"]')).toHaveCount(0);
  await expect(fork.locator('[data-look="hole"]')).toHaveCount(1);
  await expect(fork.locator('[data-look="rewritten"]')).not.toHaveCount(0);
  await expect(page.getByTestId("whatif-beliefs")).toContainText("Monday");

  await page.getByTestId("whatif-choice").selectOption("event");
  await expect(page.getByTestId("whatif-beliefs")).toContainText("No current fact changes");
  await page.getByTestId("whatif-choice").selectOption("person");
  await expect(page.getByTestId("whatif-beliefs")).toContainText("nothing");
  await expect(page.getByTestId("whatif-status")).toContainText(/Left out: \d+ memories/);
});
