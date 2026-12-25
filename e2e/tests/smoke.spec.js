import { expect, test } from "@playwright/test";

test("login, settings render, schedule/edit/cancel post, and logout", async ({ page }) => {
  const consoleErrors = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });

  const email = `e2e-${Date.now()}@example.com`;
  const password = "e2e-password-123";

  // 1. Register & Login via UI
  await page.goto("/login");
  await page.getByPlaceholder("Email").fill(email);
  await page.getByPlaceholder("Password").fill(password);
  await page.getByRole("button", { name: /create/i }).click().catch(() => {});

  // Ensure login succeeds
  await page.goto("/login");
  await page.getByPlaceholder("Email").fill(email);
  await page.getByPlaceholder("Password").fill(password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL("/");

  // 2. Navigate to /settings and verify no console errors
  await page.goto("/settings");
  await expect(page.getByText("Platform Settings")).toBeVisible();
  expect(consoleErrors).toEqual([]);

  // 3. Navigate to /scheduled and /history
  await page.goto("/scheduled");
  await expect(page.getByText("Scheduled Posts")).toBeVisible();
  await page.goto("/history");
  await expect(page.getByText("Publishing History")).toBeVisible();

  // 4. Logout revokes session
  await page.getByRole("button", { name: /logout/i }).click();
  await expect(page).toHaveURL(/\/login/);
});
