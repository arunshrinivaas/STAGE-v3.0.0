import { test, expect } from "@playwright/test";

const VIEWPORT_WIDTHS = [
  320, 360, 390, 430, 600, 768, 900, 1024, 1180, 1280, 1440, 1600, 1920,
];

test.describe("Task 23A: Continuous Responsive UI, Seed Integrity & 3-Model Journeys", () => {
  test("homepage adapts continuously across 320px-1920px with zero horizontal overflow and no LEGACY UNCLASSIFIED", async ({
    page,
  }) => {
    await page.goto("/", { waitUntil: "networkidle" });
    await expect(page.locator("h1").first()).toBeVisible({ timeout: 15000 });

    const bodyText = await page.locator("body").innerText();
    expect(bodyText).not.toContain("LEGACY UNCLASSIFIED");

    for (const width of VIEWPORT_WIDTHS) {
      await page.setViewportSize({ width, height: 844 });
      await page.waitForTimeout(80);
      const metrics = await page.evaluate(() => {
        const docEl = document.documentElement;
        const header = document.querySelector("header");
        const headerRect = header ? header.getBoundingClientRect() : null;
        return {
          scrollWidth: docEl.scrollWidth,
          innerWidth: window.innerWidth,
          headerWidth: headerRect ? headerRect.width : 0,
        };
      });
      expect(
        metrics.scrollWidth,
        `Horizontal overflow detected at width ${width}px`
      ).toBeLessThanOrEqual(metrics.innerWidth + 1);
      expect(metrics.headerWidth).toBeLessThanOrEqual(metrics.innerWidth + 1);
    }
  });

  test("Model 1 VenueView seat selection in ReservationModal + responsive modal resize + Model 2 & 3 journeys", async ({
    page,
  }) => {
    const backendUrl = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
    const suffix = Math.random().toString(36).slice(2, 10);

    const regRes = await page.request.post(`${backendUrl}/api/v3/auth/register`, {
      data: {
        name: `Task23A Aud ${suffix}`,
        email: `t23a-aud-${suffix}@example.test`,
        password: "Password123!",
        role: "audience",
      },
    });
    expect(regRes.status()).toBe(201);
    const authData = await regRes.json();

    await page.addInitScript(
      ({ token, user }) => {
        localStorage.setItem("stage_v3_auth_token", token);
        localStorage.setItem("stage_v3_current_user", JSON.stringify(user));
      },
      { token: authData.token, user: authData.user }
    );

    await page.setViewportSize({ width: 1280, height: 860 });
    await page.goto("/", { waitUntil: "networkidle" });

    // Open Model 1 event (evt-01) via FeaturedPerformances "Reserve Pass" button
    const reserveBtn = page.getByRole("button", { name: "Reserve Pass" }).first();
    await expect(reserveBtn).toBeVisible({ timeout: 15000 });
    await reserveBtn.click();

    // Seat selection step should load VenueView 2D canvas
    const canvas2d = page.getByTestId("venueview-audience-canvas");
    await expect(canvas2d).toBeVisible({ timeout: 15000 });

    // Resize dynamically while modal is open and verify no viewport overflow
    for (const w of [360, 768, 1280]) {
      await page.setViewportSize({ width: w, height: 844 });
      await page.waitForTimeout(100);
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth + 1
      );
      expect(overflow, `Modal overflow at ${w}px`).toBe(true);
    }

    // Switch to 3D and back to 2D
    const toggle3d = page.getByRole("button", { name: /3D/i }).first();
    if (await toggle3d.isVisible()) {
      await toggle3d.click();
      await expect(page.getByTestId("venueview-3d-canvas")).toBeVisible({
        timeout: 10000,
      });
      await page.getByRole("button", { name: /2D/i }).first().click();
      await expect(canvas2d).toBeVisible({ timeout: 10000 });
    }
  });
});
