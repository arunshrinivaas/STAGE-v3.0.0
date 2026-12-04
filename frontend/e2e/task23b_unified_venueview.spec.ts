import { test, expect } from "@playwright/test";

test.describe("Task 23B: Unified VenueView Booking Journey & Allocation Integrity", () => {
  test("Model 1 shows 70/15/15 without incomplete warning; Validation Blocked event is blocked", async ({
    page,
  }) => {
    const backendUrl = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
    await page.goto("/", { waitUntil: "networkidle" });
    await expect(page.locator("h1").first()).toBeVisible({ timeout: 15000 });

    // Validation-blocked synthetic event must not appear as a normal bookable card and is blocked by API
    const valViewer = await page.request.get(`${backendUrl}/api/v3/venueview/events/evt-val-01/viewer`);
    expect(valViewer.status()).toBe(200);
    expect((await valViewer.json()).pricing.is_bookable).toBe(false);

    // Normal bookable Model 1 event (evt-01) opens VenueView first and shows complete 70/15/15 economics
    await page.getByRole("button", { name: "Reserve Pass" }).first().click();
    await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible({
      timeout: 15000,
    });
    const dialogText = await page.locator("body").innerText();
    expect(dialogText).not.toContain("Allocation: Incomplete — settlement breakdown unavailable");
    expect(dialogText).toContain("Cause 70%, Performer 15%, Venue Provider 15%");
  });

  test("Model 2 & Model 3 both enter VenueView 2D/3D and preserve state across resize", async ({
    page,
  }) => {
    const backendUrl = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
    const suffix = Math.random().toString(36).slice(2, 10);
    const reg = await page.request.post(`${backendUrl}/api/v3/auth/register`, {
      data: {
        name: `T23B Aud ${suffix}`,
        email: `t23b-aud-${suffix}@example.test`,
        password: "Password123!",
        role: "audience",
      },
    });
    expect(reg.status()).toBe(201);
    const auth = await reg.json();

    await page.addInitScript(
      ({ token, user }) => {
        localStorage.setItem("stage_v3_auth_token", token);
        localStorage.setItem("stage_v3_current_user", JSON.stringify(user));
      },
      { token: auth.token, user: auth.user }
    );

    await page.setViewportSize({ width: 1280, height: 860 });
    await page.goto("/", { waitUntil: "networkidle" });

    // Model 2 (evt-04) Free RSVP -> opens VenueView 2D/3D
    await page.getByRole("button", { name: "Free RSVP" }).first().click();
    await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible({
      timeout: 15000,
    });

    // Select an available seat in 2D, toggle to 3D and back, verify selection preserved
    const availSeat = page.locator('[data-seat-status="available"]').first();
    await expect(availSeat).toBeVisible({ timeout: 10000 });
    await availSeat.click();
    const holdBtn2d = page.getByRole("button", { name: /Hold 1 Selected Seat/i }).first();
    await expect(holdBtn2d).toBeEnabled();

    await page.getByRole("button", { name: /3D/i }).first().click();
    await expect(page.getByTestId("venueview-3d-canvas")).toBeVisible({ timeout: 10000 });
    await page.getByRole("button", { name: /2D/i }).first().click();
    await expect(holdBtn2d).toBeEnabled();

    // Dynamic resize check while VenueView modal is open
    for (const w of [360, 768, 1280]) {
      await page.setViewportSize({ width: w, height: 844 });
      await page.waitForTimeout(80);
      const ok = await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth + 1
      );
      expect(ok, `Overflow at ${w}px`).toBe(true);
    }

    // Model 3 (evt-05) Open-Air GA -> opens VenueView GA zone reservation (no individual seat circles)
    await page.goto("/", { waitUntil: "domcontentloaded" });
    await page.getByRole("button", { name: "Community Free Entry" }).first().click();
    await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible({
      timeout: 15000,
    });
    await expect(page.getByRole("button", { name: /Hold \d+ GA Pass/i }).first()).toBeVisible({
      timeout: 10000,
    });
  });
});
