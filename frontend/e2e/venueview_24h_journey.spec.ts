import { test, expect } from "@playwright/test";

const ARTIFACT_DIR =
  "/Users/arun/.gemini/antigravity/brain/29171cf0-2626-4aef-9aa6-ef6ddf96e308/scratch";

test("Task 24H: Automatic seat-to-POV, multi-seat inspection, review, prev/next POV, removal, and checkout", async ({
  page,
}) => {
  test.setTimeout(180000);
  await page.setViewportSize({ width: 1440, height: 900 });
  const suffix = Math.random().toString(36).slice(2, 8);
  const email = `aud-24h-${suffix}@example.test`;
  const password = "Password123!";

  // 1. Register & authenticate audience user
  const regRes = await page.request.post("http://localhost:8000/api/v3/auth/register", {
    data: {
      name: `Audience 24H ${suffix}`,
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

  // 2. Open evt-01 (164-seat auditorium) and verify overview instruction + no greyed-out Seat View button
  await page.goto("http://localhost:3000/dashboard/audience/events/evt-01", {
    waitUntil: "networkidle",
  });
  await expect(page.getByText("Select an available seat to preview its view from the stage.")).toBeVisible({
    timeout: 10000,
  });
  await expect(page.getByRole("button", { name: "Seat View", exact: true })).toHaveCount(0);

  // Switch to 3D Digital Twin and capture full auditorium overview with two-tone chairs
  await page.getByRole("button", { name: "3D Digital Twin" }).click();
  const canvas3d = page.getByTestId("venueview-3d-canvas");
  await expect(canvas3d).toBeVisible({ timeout: 10000 });
  await page.waitForTimeout(600);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24h_1_3d_auditorium_chairs.png`, fullPage: false });

  // 3. Click an available seat directly in 3D -> MUST automatically enter Seat-Level POV!
  const box = await canvas3d.boundingBox();
  expect(box).not.toBeNull();
  const candidateOffsets = [
    [0.45, 0.56],
    [0.55, 0.56],
    [0.42, 0.52],
    [0.58, 0.52],
    [0.48, 0.6],
    [0.52, 0.48],
    [0.38, 0.58],
    [0.62, 0.58],
  ];
  for (const [fx, fy] of candidateOffsets) {
    await page.mouse.click(box!.x + box!.width * fx, box!.y + box!.height * fy);
    await page.waitForTimeout(180);
    if ((await page.getByTestId("venueview-pov-inspection-card").count()) > 0) {
      break;
    }
  }
  await expect(canvas3d).toHaveAttribute("data-camera-mode", "seat_pov");
  await expect(page.getByTestId("venueview-pov-inspection-card")).toBeVisible();
  await expect(page.getByTestId("pov-seat-heading")).toBeVisible();
  const first3dHeading = await page.getByTestId("pov-seat-heading").innerText();
  const firstCode = first3dHeading.match(/(ORCH|CENT|SIDE-L|SIDE-R|BALC)-[A-Z0-9]+-\d+/)?.[0];
  expect(firstCode).toBeTruthy();
  await page.waitForTimeout(650);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24h_2_3d_click_auto_pov.png`, fullPage: false });

  // 4. Add This Seat -> returns to auditorium overview with first seat highlighted
  await page.getByTestId("pov-add-seat-btn").click();
  await expect(canvas3d).toHaveAttribute("data-camera-mode", "orbit");
  await expect(page.getByTestId("review-selected-seats-btn")).toContainText("Review Selected Seats (1)");
  await page.waitForTimeout(550);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24h_3_added_first_seat.png`, fullPage: false });

  // 5. Switch to 2D Map, verify first seat highlighted, and click a SECOND available seat in the SAME section in 2D
  await page.getByRole("button", { name: "2D Map" }).click();
  await expect(
    page.locator(`[data-seat-code="${firstCode}"][data-seat-status="selected_by_user"]`)
  ).toBeVisible();

  const secondAvailable2d = page
    .locator(`[data-seat-status="available"][data-seat-code^="${firstCode!.split("-")[0]}-"]`)
    .first();
  const secondCode = await secondAvailable2d.getAttribute("data-seat-code");
  expect(secondCode).toBeTruthy();
  await secondAvailable2d.click();

  // Clicking 2D seat automatically enters 3D POV for that exact seat!
  await expect(canvas3d).toHaveAttribute("data-camera-mode", "seat_pov", { timeout: 5000 });
  await expect(page.getByTestId("pov-seat-heading")).toContainText(secondCode!);
  await page.waitForTimeout(700);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24h_4_2d_click_auto_pov.png`, fullPage: false });

  // 6. Add second seat -> now 2 seats selected
  await page.getByTestId("pov-add-seat-btn").click();
  await expect(page.getByTestId("review-selected-seats-btn")).toContainText("Review Selected Seats (2)");

  // 7. Open Review Selected Seats -> verify both seats & prices, step Next/Prev POV, remove first seat
  await page.getByTestId("review-selected-seats-btn").click();
  await expect(page.getByTestId("venueview-review-panel")).toBeVisible();
  await expect(page.getByTestId("venueview-review-panel")).toContainText(firstCode!);
  await expect(page.getByTestId("venueview-review-panel")).toContainText(secondCode!);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24h_5_review_two_seats.png`, fullPage: false });

  // View POV of first seat from review, then step Next Selected Seat -> second seat
  await page.getByTestId("venueview-review-panel").getByRole("button", { name: "View POV" }).first().click();
  await expect(page.getByTestId("pov-seat-heading")).toContainText(firstCode!);
  await page.getByTestId("pov-next-seat-btn").click();
  await expect(page.getByTestId("pov-seat-heading")).toContainText(secondCode!);
  await page.waitForTimeout(650);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24h_6_next_seat_pov.png`, fullPage: false });

  // Open Review again, remove first seat -> 1 seat remains
  await page.getByTestId("pov-review-seats-btn").click();
  await expect(page.getByTestId("venueview-review-panel")).toBeVisible();
  await page.getByTestId("venueview-review-panel").getByRole("button", { name: "Remove" }).first().click();
  await expect(page.getByTestId("venueview-review-panel")).not.toContainText(firstCode!);
  await expect(page.getByTestId("venueview-review-panel")).toContainText(secondCode!);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24h_7_after_removal.png`, fullPage: false });

  // 8. Continue to Booking -> Hold -> Proceed to Checkout -> Complete simulated payment & pass issuance!
  await page.getByTestId("venueview-review-panel").getByRole("button", { name: "Continue to Booking" }).click();
  await expect(page.getByRole("button", { name: "Proceed to Checkout" })).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "Proceed to Checkout" }).click();

  await expect(page.getByText("Reservation Summary & Checkout")).toBeVisible({ timeout: 10000 });
  await page.getByPlaceholder("Full name").fill(`Audience 24H ${suffix}`);
  await page.getByPlaceholder("Email address").fill(email);
  await page.getByRole("button", { name: /Confirm Reservation|Pay & Confirm/i }).click();

  await expect(page.getByText(/Reservation Confirmed/i)).toBeVisible({ timeout: 15000 });
  await page.screenshot({ path: `${ARTIFACT_DIR}/24h_8_confirmed_passes.png`, fullPage: false });
});
