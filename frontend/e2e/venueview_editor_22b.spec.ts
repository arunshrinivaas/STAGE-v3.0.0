import { test, expect } from "@playwright/test";
import {
  canvasToWorld,
  computeSeatRowPositions,
  DEFAULT_PIXELS_PER_METER,
  isPointWithinBounds,
  snapToGrid,
  worldToCanvas,
} from "../src/lib/venueview/coordinates";

test.describe("Task 22B: VenueView Visual Layout Editor", () => {
  test("coordinate transformation math preserves right-handed metric conventions", () => {
    const vp = {
      width: 820,
      height: 600,
      panX: 36,
      panY: -24,
      zoom: 1.5,
      pixelsPerMeter: DEFAULT_PIXELS_PER_METER,
    };

    const canvasPt = worldToCanvas(4.25, -3.5, vp);
    const roundTrip = canvasToWorld(canvasPt.px, canvasPt.py, vp);
    expect(roundTrip.x_m).toBeCloseTo(4.25, 3);
    expect(roundTrip.z_m).toBeCloseTo(-3.5, 3);

    expect(snapToGrid(2.37, 0.5, true)).toBe(2.5);
    expect(snapToGrid(2.37, 0.5, false)).toBe(2.37);

    expect(isPointWithinBounds(10, 15, { width_m: 40, depth_m: 50, height_m: 15 })).toBe(true);
    expect(isPointWithinBounds(25, 0, { width_m: 40, depth_m: 50, height_m: 15 })).toBe(false);

    const rowPts = computeSeatRowPositions(0, 6, 4, 1.0, 0);
    expect(rowPts.map((p) => p.x_m)).toEqual([-1.5, -0.5, 0.5, 1.5]);
    expect(rowPts.every((p) => p.z_m === 6)).toBe(true);
  });

  test("provider creates draft, places components, generates seats, reloads, publishes, clones, and blocks non-provider", async ({
    page,
  }) => {
    const backendUrl = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
    const suffix = Math.random().toString(36).slice(2, 10);

    // 1. Register isolated provider + audience users and a provider venue via API
    const provReg = await page.request.post(`${backendUrl}/api/v3/auth/register`, {
      data: {
        name: `VV UI Provider ${suffix}`,
        email: `vv-ui-prov-${suffix}@example.test`,
        password: "Password123!",
        role: "provider",
      },
    });
    expect(provReg.status()).toBe(201);
    const provAuth = await provReg.json();

    const audReg = await page.request.post(`${backendUrl}/api/v3/auth/register`, {
      data: {
        name: `VV UI Aud ${suffix}`,
        email: `vv-ui-aud-${suffix}@example.test`,
        password: "Password123!",
        role: "audience",
      },
    });
    expect(audReg.status()).toBe(201);
    const audAuth = await audReg.json();

    const venueRes = await page.request.post(`${backendUrl}/api/v3/venues`, {
      headers: { Authorization: `Bearer ${provAuth.token}` },
      data: {
        name: `VV UI Hall ${suffix}`,
        venueType: "Concert Hall",
        location: { address: "100 Marina Rd", neighborhood: "Mylapore", city: "Chennai" },
        capacity: { seated: 200, standing: 50, formatted: "200 seated / 50 standing" },
        suitableCategories: ["Classical", "Music"],
        amenities: ["Acoustic Shell"],
        availabilityNotice: "Open",
        availabilityStatus: "open_slots",
        host: { name: `VV UI Provider ${suffix}`, role: "Venue Host", policy: "Standard" },
        imageUrl: "https://example.com/hall.jpg",
      },
    });
    expect(venueRes.status()).toBe(201);
    const venue = await venueRes.json();

    // 2. Verify non-provider (audience) cannot access /dashboard/provider/venueview
    await page.goto("/login");
    await page.evaluate(
      ({ token, user }) => {
        localStorage.setItem("stage_auth_token", token);
        localStorage.setItem("stage_v3_auth_token", token);
        localStorage.setItem("stage_current_user", JSON.stringify(user));
      },
      { token: audAuth.token, user: audAuth.user }
    );
    await page.goto("/dashboard/provider/venueview");
    await page.waitForTimeout(1000);
    expect(page.url()).not.toContain("/dashboard/provider/venueview");

    // 3. Authenticate as provider and open /dashboard/provider/venueview
    await page.evaluate(
      ({ token, user }) => {
        localStorage.setItem("stage_auth_token", token);
        localStorage.setItem("stage_v3_auth_token", token);
        localStorage.setItem("stage_current_user", JSON.stringify(user));
      },
      { token: provAuth.token, user: provAuth.user }
    );
    await page.goto("/dashboard/provider/venueview");
    await expect(page.getByRole("heading", { name: "VenueView Visual Layout Editor" })).toBeVisible({
      timeout: 15000,
    });

    // Select the newly created venue
    await page.selectOption("#vv-venue-select", venue.id);

    // 4. Create new draft
    await page.getByRole("button", { name: "New Draft" }).click();
    await expect(page.getByText(/v1 · DRAFT/)).toBeVisible({ timeout: 10000 });

    // 5. Place Stage Area and Seating Section on canvas
    const canvas = page.getByTestId("venueview-canvas");
    await page.getByRole("button", { name: "Stage Area" }).click();
    await canvas.click({ position: { x: 410, y: 220 } });
    await expect(page.getByText(/Placed component at/)).toBeVisible({ timeout: 10000 });

    await page.getByRole("button", { name: "Seating Section" }).click();
    await canvas.click({ position: { x: 410, y: 380 } });
    await expect(page.getByText(/Placed component at/)).toBeVisible({ timeout: 10000 });

    // 6. Generate 6 seats in Row A
    await page.fill("#vv-gen-count", "6");
    await page.getByRole("button", { name: "Generate Seats" }).click();
    await expect(page.getByText("Generated 6 seats in Row A.")).toBeVisible({ timeout: 10000 });

    // Verify Capacity & Validation shows 6 reserved / 6 total
    await expect(page.locator("section", { hasText: "Capacity & Validation" })).toContainText("6");

    // Zoom & Grid controls
    await page.getByRole("button", { name: "Zoom +" }).click();
    await expect(page.getByText(/Zoom: 115%/)).toBeVisible();
    await page.selectOption("#vv-grid-spacing", "2");
    await expect(page.getByText(/Grid: 2m/)).toBeVisible();

    await page.screenshot({
      path: "../docs/screenshots/venueview-editor-draft.png",
      fullPage: true,
    });

    // 7. Reload page and confirm persisted layout & 6 seats survive reload
    await page.reload();
    await expect(page.getByRole("heading", { name: "VenueView Visual Layout Editor" })).toBeVisible({
      timeout: 15000,
    });
    await page.selectOption("#vv-venue-select", venue.id);
    await expect(page.locator('[data-seat-code]')).toHaveCount(6, { timeout: 10000 });

    // 8. Publish layout & verify immutability + Edit as New Draft
    await page.getByRole("button", { name: "Publish Layout" }).click();
    await expect(page.getByText(/v1 · PUBLISHED/)).toBeVisible({ timeout: 10000 });
    await expect(page.getByRole("button", { name: "Save Draft" })).toBeDisabled();

    await page.screenshot({
      path: "../docs/screenshots/venueview-editor-published.png",
      fullPage: true,
    });

    await page.getByRole("button", { name: "Edit as New Draft" }).click();
    await expect(page.getByText(/v2 · DRAFT/)).toBeVisible({ timeout: 10000 });
  });
});
