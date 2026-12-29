import { expect, test } from "@playwright/test";

test("erasing a fact turns its summaries to ciphertext, and sleep writes new ones", async ({ page }) => {
  await page.goto("/");
  const demo = page.getByTestId("erasure");
  await expect(demo).toHaveAttribute("data-erased", "0");
  await expect(demo.getByText("walnuts")).toHaveCount(3);
  await demo.getByRole("button", { name: "Erase: Ana is allergic to walnuts." }).click();
  await expect(demo).toHaveAttribute("data-erased", "1");
  await expect(demo.getByText("walnuts")).toHaveCount(0);
  const gone = demo.locator('.sealed[data-state="gone"]');
  await expect(gone).toHaveCount(3);
  await expect(gone.first().locator("p")).toHaveText(/^[0-9a-f]{60,}$/);
  await expect(demo.getByText("Bo repaired the blue bike. Bo plays the violin on Fridays.")).toBeVisible();
  await expect(page.getByTestId("erasure-status")).toContainText("2 derived pages became unreadable");

  await page.getByTestId("erasure-sleep").click();
  await expect(gone).toHaveCount(1);
  await expect(demo.getByText("walnuts")).toHaveCount(0);
  await expect(demo.getByText("Ana moved to Porto.")).toHaveCount(3);
});
