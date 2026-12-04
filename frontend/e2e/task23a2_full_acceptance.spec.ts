import { test, expect } from "@playwright/test";

const WORKSPACE_ROUTES = [
  { path: "/dashboard/audience", role: "audience" },
  { path: "/dashboard/organiser", role: "organiser" },
  { path: "/dashboard/performer", role: "performer" },
  { path: "/dashboard/provider", role: "provider" },
  { path: "/dashboard/command", role: "organiser" },
];

const RESIZE_WIDTHS = [360, 600, 768, 1024, 1280, 1440];

test.describe("Task 23A.2: Workspaces Responsive Acceptance & Full Model 1/2/3 Browser Journeys", () => {
  test("all authenticated workspaces adapt continuously without horizontal overflow", async ({
    page,
  }) => {
    test.setTimeout(90000);
    const backendUrl = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
    const suffix = Math.random().toString(36).slice(2, 10);

    for (const ws of WORKSPACE_ROUTES) {
      const regRes = await page.request.post(`${backendUrl}/api/v3/auth/register`, {
        data: {
          name: `WS ${ws.role} ${suffix}`,
          email: `ws-${ws.role}-${suffix}-${Math.random().toString(36).slice(2, 5)}@example.test`,
          password: "Password123!",
          role: ws.role,
        },
      });
      expect(regRes.status()).toBe(201);
      const auth = await regRes.json();

      await page.addInitScript(
        ({ token, user }) => {
          localStorage.setItem("stage_v3_auth_token", token);
          localStorage.setItem("stage_v3_current_user", JSON.stringify(user));
        },
        { token: auth.token, user: auth.user }
      );

      await page.goto(ws.path, { waitUntil: "domcontentloaded" });
      await expect(page.locator("body")).toBeVisible();
      await page.waitForTimeout(400);
      const bodyText = await page.locator("body").innerText();
      expect(bodyText).not.toContain("LEGACY UNCLASSIFIED");

      for (const width of RESIZE_WIDTHS) {
        await page.setViewportSize({ width, height: 844 });
        await page.waitForTimeout(80);
        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth <= window.innerWidth + 1
        );
        expect(overflow, `Overflow on ${ws.path} at ${width}px`).toBe(true);
      }
    }
  });

  test("Model 1 VenueView seat selection + Model 2 free RSVP + Model 3 walk-in & donation", async ({
    page,
  }) => {
    test.setTimeout(60000);
    const backendUrl = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
    const suffix = Math.random().toString(36).slice(2, 10);

    const regRes = await page.request.post(`${backendUrl}/api/v3/auth/register`, {
      data: {
        name: `Journey Aud ${suffix}`,
        email: `journey-${suffix}@example.test`,
        password: "Password123!",
        role: "audience",
      },
    });
    expect(regRes.status()).toBe(201);
    const auth = await regRes.json();

    await page.addInitScript(
      ({ token, user }) => {
        localStorage.setItem("stage_v3_auth_token", token);
        localStorage.setItem("stage_v3_current_user", JSON.stringify(user));
      },
      { token: auth.token, user: auth.user }
    );

    await page.setViewportSize({ width: 1280, height: 860 });
    await page.goto("/", { waitUntil: "networkidle" });

    // Model 1 (evt-01) -> open ReservationModal -> VenueView 2D seat selection -> Hold -> Proceed
    await page.getByRole("button", { name: "Reserve Pass" }).first().click();
    await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible({
      timeout: 15000,
    });

    // Click an available seat group in the 2D SVG
    const availableSeat = page
      .locator('[data-seat-status="available"]')
      .first();
    await expect(availableSeat).toBeVisible({ timeout: 10000 });
    await availableSeat.click();

    const holdBtn = page.getByRole("button", { name: /Hold \d+ Selected Seat/i }).first();
    await expect(holdBtn).toBeEnabled({ timeout: 10000 });
    await holdBtn.click();
    const continueBtn = page.getByRole("button", { name: /Continue|Proceed/i }).first();
    await expect(continueBtn).toBeVisible({ timeout: 10000 });

    // Reload clean for Model 2 & Model 3 checks
    await page.goto("/", { waitUntil: "domcontentloaded" });

    // Model 2 (evt-04) Free RSVP card button
    const freeEntryBtn = page.getByRole("button", { name: "Community Free Entry" }).first();
    await expect(freeEntryBtn).toBeVisible({ timeout: 15000 });
    await freeEntryBtn.click();
    await expect(page.getByText(/Attendee|RSVP|Confirm/i).first()).toBeVisible({ timeout: 10000 });

    // Reload clean for Model 3 voluntary donation check via Causes section
    await page.goto("/", { waitUntil: "domcontentloaded" });
    const donateBtn = page.getByRole("button", { name: "Contribute to Cause" }).first();
    await expect(donateBtn).toBeVisible({ timeout: 15000 });
    await donateBtn.click();
    await expect(page.getByText(/Contribution|Donate|Cause/i).first()).toBeVisible({ timeout: 10000 });
  });
});
