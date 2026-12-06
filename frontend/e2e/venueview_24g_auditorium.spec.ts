import { test, expect } from "@playwright/test";

const ARTIFACT_DIR =
  "/Users/arun/.gemini/antigravity/brain/29171cf0-2626-4aef-9aa6-ef6ddf96e308/scratch";

test("Task 24G: 164-seat auditorium, 3D raycast selection, 2D/3D sync, front/rear seat POV, and checkout", async ({
  page,
}) => {
  test.setTimeout(60000);
  await page.setViewportSize({ width: 1440, height: 900 });
  const suffix = Math.random().toString(36).slice(2, 8);
  const email = `aud-24g-${suffix}@example.test`;
  const password = "Password123!";

  // 1. Register & authenticate audience user
  const regRes = await page.request.post("http://localhost:8000/api/v3/auth/register", {
    data: {
      name: `Audience 24G ${suffix}`,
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

  // 2. Navigate to evt-01 (The Vault Amphitheater — 164 seats)
  await page.goto("http://localhost:3000/dashboard/audience/events/evt-01", {
    waitUntil: "networkidle",
  });
  await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible({ timeout: 10000 });

  // Verify 100-200+ seats rendered in 2D (164 individual seats)
  const seatCount2D = await page.locator('[data-seat-id]').count();
  expect(seatCount2D).toBeGreaterThanOrEqual(160);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24g_1_2d_full_auditorium.png`, fullPage: false });

  // Verify booked/held seats cannot be selected (disabled checkbox)
  const disabledSeats = page.locator('input[type="checkbox"][disabled]');
  expect(await disabledSeats.count()).toBeGreaterThanOrEqual(1);

  // 3. Switch to 3D Digital Twin & verify 164-seat auditorium overview
  await page.getByRole("button", { name: "3D Digital Twin" }).click();
  const canvas3d = page.getByTestId("venueview-3d-canvas");
  await expect(canvas3d).toBeVisible({ timeout: 10000 });
  expect(Number(await canvas3d.getAttribute("data-seat-count"))).toBeGreaterThanOrEqual(160);
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24g_2_3d_auditorium_overview.png`, fullPage: false });

  // 4. Click directly on a 3D seat via pointer raycast on the WebGL canvas
  const box = await canvas3d.boundingBox();
  expect(box).not.toBeNull();
  let pickedX = 0;
  let pickedY = 0;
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
    const cx = box!.x + box!.width * fx;
    const cy = box!.y + box!.height * fy;
    await page.mouse.click(cx, cy);
    await page.waitForTimeout(150);
    if ((await page.getByTestId("venueview-3d-selected-seat").count()) > 0) {
      pickedX = cx;
      pickedY = cy;
      break;
    }
  }
  await expect(page.getByTestId("venueview-3d-selected-seat")).toBeVisible({ timeout: 5000 });
  const selectedText = await page.getByTestId("venueview-3d-selected-seat").innerText();
  const codeMatch = selectedText.match(/(ORCH|CENT|SIDE-L|SIDE-R|BALC)-[A-Z0-9]+-\d+/);
  expect(codeMatch).not.toBeNull();
  const pickedCode = codeMatch![0];
  await page.screenshot({ path: `${ARTIFACT_DIR}/24g_3_3d_seat_selected.png`, fullPage: false });

  // 5. Switch to 2D Map and verify the exact same seat is highlighted (bidirectional sync)
  await page.getByRole("button", { name: "2D Map" }).click();
  await expect(
    page.locator(`[data-seat-code="${pickedCode}"][data-seat-status="selected_by_user"]`)
  ).toBeVisible();
  await page.screenshot({ path: `${ARTIFACT_DIR}/24g_4_2d_sync_highlighted.png`, fullPage: false });

  // 6. Switch back to 3D and click the same seat again to verify deselection
  await page.getByRole("button", { name: "3D Digital Twin" }).click();
  await page.waitForTimeout(300);
  await page.mouse.click(pickedX, pickedY);
  await page.waitForTimeout(200);
  await expect(page.getByTestId("venueview-3d-selected-seat")).toHaveCount(0);

  // 7. Test Front-Row Seat POV (Orchestra Row A) vs Rear Balcony Seat POV (BALC Row L)
  await page.getByRole("button", { name: /Orchestra Reserved/i }).click();
  const frontSeatCheckbox = page
    .locator('label:has-text("ORCH-A-") input[type="checkbox"]:not([disabled])')
    .first();
  await frontSeatCheckbox.check();
  await page.getByTestId("venueview-pov-btn").click();
  await expect(canvas3d).toHaveAttribute("data-camera-mode", "seat_pov");
  await page.waitForTimeout(800);
  const frontEye = await canvas3d.getAttribute("data-eye-pos");
  const frontDist = Number(await canvas3d.getAttribute("data-sightline-dist"));
  expect(frontDist).toBeGreaterThan(4);
  expect(frontDist).toBeLessThan(12);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24g_5_pov_front_row.png`, fullPage: false });

  // Select Rear Balcony Seat (BALC-L-*) -> POV camera must automatically move to rear balcony
  await page.getByRole("button", { name: /Upper Balcony/i }).click();
  const rearSeatCheckbox = page
    .locator('label:has-text("BALC-L-") input[type="checkbox"]:not([disabled])')
    .first();
  await rearSeatCheckbox.check();
  await page.waitForTimeout(850);
  const rearEye = await canvas3d.getAttribute("data-eye-pos");
  const rearDist = Number(await canvas3d.getAttribute("data-sightline-dist"));
  expect(rearEye).not.toBe(frontEye);
  expect(rearDist).toBeGreaterThan(frontDist + 10);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24g_6_pov_rear_balcony.png`, fullPage: false });

  // 8. Exit Seat POV -> restores auditorium overview
  await page.getByTestId("venueview-pov-btn").click();
  await expect(canvas3d).toHaveAttribute("data-camera-mode", "orbit");
  await page.waitForTimeout(700);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24g_7_exit_pov_overview.png`, fullPage: false });

  // 9. Hold selected seat and proceed to checkout
  const holdBtn = page.getByRole("button", { name: /Hold .* Selected Seat/i });
  await holdBtn.click();
  await expect(page.getByRole("button", { name: "Proceed to Checkout" })).toBeVisible({
    timeout: 10000,
  });
  await page.getByRole("button", { name: "Proceed to Checkout" }).click();
  await expect(page.getByText("Reservation Summary & Checkout")).toBeVisible({ timeout: 10000 });
  await page.screenshot({ path: `${ARTIFACT_DIR}/24g_8_hold_and_checkout.png`, fullPage: false });
});
