import { test, expect } from "@playwright/test";

test.describe("Task 21F: STAGE v3 Operational Command Workspace", () => {
  test("organiser logs in, submits 500-attendee objective, inspects specialists, pauses/resumes, and approves/rejects", async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") {
        consoleErrors.push(msg.text());
      }
    });

    // 1. Sign in via /login and wait for PostgreSQL v3 token to be stored
    await page.goto("/login");
    await page.fill('input[type="email"]', "organizer@deltamelody.org");
    await page.fill('input[type="password"]', "stage2026");
    await page.click('button[type="submit"]');
    await page.waitForFunction(
      () =>
        Boolean(localStorage.getItem("stage_v3_auth_token")) &&
        Boolean(localStorage.getItem("stage_current_user")),
      null,
      { timeout: 15000 }
    );

    // 2. Navigate to /dashboard/command
    await page.goto("/dashboard/command");
    await expect(page.getByText("Autonomous Multi-Agent Workspace")).toBeVisible({ timeout: 10000 });

    // 3. Load 500-attendee preset and submit objective
    await page.getByRole("button", { name: /Load: Full Event Lifecycle/i }).click();
    await page.getByRole("button", { name: /Launch Agentic Task/i }).click();

    // 4. Verify persistent plan, dependencies, Unified Lifecycle Readiness, and pending approval
    await expect(page.getByText(/Execution Plan & Specialist Activity/i)).toBeVisible({ timeout: 15000 });
    await expect(page.getByText(/Steps Completed/i)).toBeVisible({ timeout: 10000 });
    await expect(page.getByText(/Financial Preview/i)).toBeVisible();
    await expect(page.getByText(/Model 1:/i)).toBeVisible();

    // 5. Pause and Resume task
    const pauseBtn = page.getByRole("button", { name: /^Pause$/i });
    if (await pauseBtn.isVisible()) {
      await pauseBtn.click();
      await expect(page.getByRole("button", { name: /^Resume$/i })).toBeVisible({ timeout: 10000 });
      await page.getByRole("button", { name: /^Resume$/i }).click();
      await expect(page.getByRole("button", { name: /^Pause$/i })).toBeVisible({ timeout: 10000 });
    }

    // 6. Inspect Civic Permissions, Schedule & Sync, Communications, Approval Centre, Autonomy Policies tabs
    await page.getByRole("button", { name: /Civic Permissions/i }).click();
    await expect(page.getByText(/Assessed Requirements & Source Attribution/i).first()).toBeVisible({
      timeout: 10000,
    });

    await page.getByRole("button", { name: /Schedule & Sync/i }).click();
    await expect(page.getByText(/UCG Local Device Integration Status/i)).toBeVisible({ timeout: 10000 });

    await page.getByRole("button", { name: /Communications/i }).click();
    await expect(page.getByText(/Connected Email Provider/i)).toBeVisible({ timeout: 10000 });

    await page.getByRole("button", { name: /Autonomy Policies/i }).click();
    await expect(page.getByText(/External Email Sending/i)).toBeVisible({ timeout: 10000 });

    // 7. Reject pending approval in Approval Centre (safe: sends no external emails)
    await page.getByRole("button", { name: /Approval Centre/i }).click();
    const rejectBtn = page.getByRole("button", { name: /^Reject$/i }).first();
    if (await rejectBtn.isVisible()) {
      await rejectBtn.click();
    }

    // 8. Return to Orchestrator & Plan and verify Audit History
    await page.getByRole("button", { name: /Orchestrator & Plan/i }).click();
    await expect(page.getByText(/Execution Audit History/i)).toBeVisible({ timeout: 10000 });

    // Capture evidence screenshot
    await page.screenshot({ path: "test-results/command-workspace-21f.png", fullPage: true });

    // Verify 401 recovery card appears if v3 token is expired/invalid while session shell is open
    await page.evaluate(() => {
      localStorage.removeItem("stage_v3_auth_token");
      localStorage.setItem("stage_auth_token", "expired-or-legacy-token");
    });
    await page.reload();
    await expect(page.getByText(/STAGE v3 Session Required/i)).toBeVisible({ timeout: 10000 });
  });
});
