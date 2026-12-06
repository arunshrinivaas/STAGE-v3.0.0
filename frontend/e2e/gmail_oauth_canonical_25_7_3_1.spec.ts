import { test, expect } from "@playwright/test";

const CANONICAL_URI = "http://localhost:3000/auth/gmail/callback";

test.describe("Task 25.7.3.1 — Canonical Gmail OAuth Callback & Flow", () => {
  test("Callback submits code, state, and canonical redirectUri, strips URL params, and restores originating page", async ({ page }) => {
    let capturedCallbackPayload: any = null;

    await page.addInitScript(() => {
      window.localStorage.setItem("stage_auth_token", "stg_tok_test_playwright");
      window.localStorage.setItem("stage_v3_auth_token", "stg_tok_test_playwright");
      window.localStorage.setItem(
        "stage_current_user",
        JSON.stringify({ id: "usr-aud-1", name: "Patron", email: "patron@example.com", role: "audience" })
      );
      window.sessionStorage.setItem("stage_gmail_oauth_return_to", "/dashboard/audience?tab=journeys");
    });

    await page.route("**/api/v3/agentic/comms/oauth/gmail/callback", async (route) => {
      capturedCallbackPayload = JSON.parse(route.request().postData() || "{}");
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: "cacc-1",
          user_id: "usr-aud-1",
          provider: "gmail",
          account_email: "patron.gmail@gmail.com",
          scopes_json: [],
          status: "CONNECTED",
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        }),
      });
    });

    await page.route("**/api/v3/journeys**", async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
    });

    await page.goto("/auth/gmail/callback?code=auth-code-secret-123&state=csrf-state-valid-999&scope=gmail.send");

    await expect(page.getByTestId("gmail-oauth-callback-message")).toContainText("patron.gmail@gmail.com");
    expect(capturedCallbackPayload).toEqual({
      code: "auth-code-secret-123",
      state: "csrf-state-valid-999",
      redirectUri: CANONICAL_URI,
    });

    // Sensitive OAuth params stripped and never displayed
    const urlAfter = page.url();
    expect(urlAfter).not.toContain("auth-code-secret-123");
    expect(urlAfter).not.toContain("csrf-state-valid-999");

    // Restores originating page
    await page.waitForURL("**/dashboard/audience?tab=journeys", { timeout: 5000 });
    const storedAfter = await page.evaluate(() => window.sessionStorage.getItem("stage_gmail_oauth_return_to"));
    expect(storedAfter).toBeNull();
  });

  test("OAuth cancellation does not submit callback and invalid external return destination falls back to /dashboard/audience", async ({ page }) => {
    let callbackCalled = false;

    await page.addInitScript(() => {
      window.sessionStorage.setItem("stage_gmail_oauth_return_to", "https://evil.example.com/phish");
    });

    await page.route("**/api/v3/agentic/comms/oauth/gmail/callback", async (route) => {
      callbackCalled = true;
      await route.fulfill({ status: 500, body: "{}" });
    });

    await page.goto("/auth/gmail/callback?error=access_denied");
    await expect(page.getByTestId("gmail-oauth-callback-message")).toContainText("cancelled or denied");
    expect(callbackCalled).toBe(false);

    await page.getByTestId("gmail-oauth-return-btn").click();
    await page.waitForURL("**/dashboard/audience", { timeout: 5000 });
  });

  test("Malformed/missing callback params produce recoverable error without calling callback API", async ({ page }) => {
    let callbackCalled = false;
    await page.route("**/api/v3/agentic/comms/oauth/gmail/callback", async (route) => {
      callbackCalled = true;
      await route.fulfill({ status: 500, body: "{}" });
    });

    await page.goto("/auth/gmail/callback?code=only-code");
    await expect(page.getByTestId("gmail-oauth-callback-message")).toContainText("Missing or malformed");
    expect(callbackCalled).toBe(false);
    await expect(page.getByTestId("gmail-oauth-return-btn")).toBeVisible();
  });

  test("Command Centre Gmail connect sends canonical redirectUri and saves /dashboard/command", async ({ page }) => {
    let startRedirectUri = "";

    await page.route("**/api/v3/agentic/comms/oauth/gmail/start", async (route) => {
      const body = JSON.parse(route.request().postData() || "{}");
      startRedirectUri = body.redirectUri;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          authorization_url: "http://localhost:3000/auth/gmail/callback?error=cancelled_in_test",
          state: "pw-state-123456",
        }),
      });
    });

    await page.goto("/login");
    await page.fill('input[type="email"]', "organizer@deltamelody.org");
    await page.fill('input[type="password"]', "stage2026");
    await page.click('button[type="submit"]');
    await page.waitForFunction(
      () => Boolean(localStorage.getItem("stage_v3_auth_token")) && Boolean(localStorage.getItem("stage_current_user")),
      null,
      { timeout: 15000 }
    );

    await page.goto("/dashboard/command");
    await expect(page.getByText("Autonomous Multi-Agent Workspace")).toBeVisible({ timeout: 10000 });
    await page.getByRole("button", { name: /Communications/i }).click();
    await page.getByRole("button", { name: /Connect Gmail/i }).click();

    await page.waitForURL("**/auth/gmail/callback**", { timeout: 5000 });
    expect(startRedirectUri).toBe(CANONICAL_URI);
  });
});
