import { test, expect } from "@playwright/test";

const ARTIFACT_DIR =
  "/Users/arun/.gemini/antigravity/brain/29171cf0-2626-4aef-9aa6-ef6ddf96e308/scratch";

test("Audience booking journey: Event -> Book -> 2D/3D Twin -> Seat View -> Hold -> Attendees", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const suffix = Math.random().toString(36).slice(2, 8);
  const email = `aud-24f-${suffix}@example.test`;
  const password = "Password123!";

  // 1. Register an audience user on the live backend and sign in via /login
  const regRes = await page.request.post("http://localhost:8000/api/v3/auth/register", {
    data: {
      name: `Audience 24F ${suffix}`,
      email,
      password,
      role: "audience",
    },
  });
  expect(regRes.status()).toBe(201);
  const aud = await regRes.json();

  await page.goto("http://localhost:3000/login", { waitUntil: "networkidle" });
  await page.evaluate(
    ({ token, user }) => {
      localStorage.setItem("stage_auth_token", token);
      localStorage.setItem("stage_v3_auth_token", token);
      localStorage.setItem("stage_current_user", JSON.stringify(user));
    },
    { token: aud.token, user: aud.user }
  );

  // 2. Open Audience Dashboard & verify event card + Book button
  await page.goto("http://localhost:3000/dashboard/audience", { waitUntil: "networkidle" });
  await page.waitForSelector("text=Echoes of the Ghats", { timeout: 10000 });
  await page.screenshot({ path: `${ARTIFACT_DIR}/24f_1_audience_events.png`, fullPage: false });

  // Open ReservationModal directly from "Book Pass" -> verify VenueView opens
  await page.getByRole("button", { name: "Book Pass" }).first().click();
  await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible({ timeout: 10000 });
  await page.screenshot({ path: `${ARTIFACT_DIR}/24f_2_reservation_modal_venueview.png`, fullPage: false });

  // Close modal and navigate to dedicated seat selection route for evt-01 for full-page screenshots
  await page.getByRole("button", { name: "Close dialog" }).click();
  await page.goto("http://localhost:3000/dashboard/audience/events/evt-01", {
    waitUntil: "networkidle",
  });

  // 3. Verify 2D Map renders
  await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible({ timeout: 10000 });
  await page.screenshot({ path: `${ARTIFACT_DIR}/24f_3_venueview_2d.png`, fullPage: false });

  // 4. Select an available seat in the accessible seat selector
  const firstSeatCheckbox = page
    .locator('input[type="checkbox"]:not([disabled])')
    .first();
  await firstSeatCheckbox.check();

  // 5. Switch to 3D Digital Twin & verify WebGL canvas + camera controls
  await page.getByRole("button", { name: "3D Digital Twin" }).click();
  await expect(page.getByTestId("venueview-3d-canvas")).toBeVisible({ timeout: 10000 });
  await expect(page.getByTestId("venueview-3d-source-badge")).toBeVisible();
  await page.getByRole("button", { name: "Focus Seat POV" }).click();
  await expect(page.getByTestId("venueview-sightline-info")).toBeVisible();
  await page.waitForTimeout(800);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24f_4_venueview_3d.png`, fullPage: false });

  // 6. Open Immersive Seat View & verify telemetry + truthful unavailable fallback
  await page.getByRole("button", { name: "Immersive Seat View" }).click();
  await expect(page.getByTestId("venueview-seat-view-panel")).toBeVisible();
  await expect(page.getByTestId("seat-view-photo-unavailable")).toBeVisible();
  await expect(page.getByText("Viewing Distance")).toBeVisible();
  await page.screenshot({ path: `${ARTIFACT_DIR}/24f_5_seat_view.png`, fullPage: false });

  // 7. Return to 3D/2D, Hold selected seat, and verify reservation continuation
  await page.getByRole("button", { name: "Return to 2D Map" }).click();
  const holdBtn = page.getByRole("button", { name: /Hold .* Seat|Hold .* Pass/i });
  await holdBtn.click();
  await expect(page.getByRole("button", { name: "Proceed to Checkout" })).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "Proceed to Checkout" }).click();
  await expect(page.getByText("Reservation Summary & Checkout")).toBeVisible({ timeout: 10000 });
  await page.screenshot({ path: `${ARTIFACT_DIR}/24f_6_reservation_checkout.png`, fullPage: false });

  // 8. Verify Outdoor Explore on evt-05 (Sunken Garden Pavilion)
  await page.goto("http://localhost:3000/dashboard/audience/events/evt-05", {
    waitUntil: "networkidle",
  });
  await expect(page.getByRole("button", { name: "Outdoor Explore" })).toBeVisible({
    timeout: 10000,
  });
  await page.getByRole("button", { name: "Outdoor Explore" }).click();
  await expect(page.getByTestId("venueview-outdoor-explore")).toBeVisible();
  await page.screenshot({ path: `${ARTIFACT_DIR}/24f_7_outdoor_explore.png`, fullPage: false });
});
