import { test, expect } from "@playwright/test";

const ARTIFACT_DIR =
  "/Users/arun/.gemini/antigravity/brain/29171cf0-2626-4aef-9aa6-ef6ddf96e308/scratch";

test("Task 24I: Event thumbnail audit, Discover, Audience Dashboard, and VenueView 24H E2E", async ({
  page,
}) => {
  test.setTimeout(180000);
  await page.setViewportSize({ width: 1440, height: 900 });

  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const failedRequests: Array<{ url: string; status: number | string }> = [];
  const failedImages: string[] = [];

  page.on("pageerror", (err) => {
    pageErrors.push(err.message);
  });
  page.on("console", (msg) => {
    if (msg.type() === "error" && !msg.text().includes("401 (Unauthorized)")) {
      consoleErrors.push(msg.text());
    }
  });
  page.on("response", (res) => {
    if (res.status() >= 400 && !res.url().includes("favicon.ico")) {
      failedRequests.push({ url: res.url(), status: res.status() });
      if (res.request().resourceType() === "image") {
        failedImages.push(`${res.status()} ${res.url()}`);
      }
    }
  });
  page.on("requestfailed", (req) => {
    failedRequests.push({ url: req.url(), status: req.failure()?.errorText || "failed" });
    if (req.resourceType() === "image") {
      failedImages.push(`FAILED ${req.url()}`);
    }
  });

  // 1. Register & authenticate audience user
  const suffix = Math.random().toString(36).slice(2, 8);
  const email = `aud-24i-${suffix}@example.test`;
  const password = "Password123!";
  const regRes = await page.request.post("http://localhost:8000/api/v3/auth/register", {
    data: { name: `Audience 24I ${suffix}`, email, password, role: "audience" },
  });
  expect(regRes.status()).toBe(201);
  const aud = await regRes.json();

  // Audit backend /api/v3/events directly
  const apiEventsRes = await page.request.get("http://localhost:8000/api/v3/events");
  expect(apiEventsRes.status()).toBe(200);
  const apiEvents = await apiEventsRes.json();
  expect(apiEvents.length).toBeGreaterThanOrEqual(8);

  await page.goto("http://localhost:3000/login", { waitUntil: "networkidle" });
  await page.evaluate(
    ({ token, user }) => {
      localStorage.setItem("stage_auth_token", token);
      localStorage.setItem("stage_v3_auth_token", token);
      localStorage.setItem("stage_current_user", JSON.stringify(user));
    },
    { token: aud.token, user: aud.user }
  );

  // 2. Public Discover Page: verify every visible event card thumbnail
  await page.goto("http://localhost:3000/", { waitUntil: "networkidle" });
  await expect(page.getByText("Echoes of the Ghats").first()).toBeVisible({ timeout: 10000 });
  await page.getByRole("heading", { name: /Echoes of the Ghats/i }).first().scrollIntoViewIfNeeded();
  await page.waitForTimeout(500);

  const discoverImgs = await page.locator('[data-testid="event-thumbnail-image"]').count();
  const discoverFallbacks = await page.locator('[data-testid="event-thumbnail-fallback"]').count();
  expect(discoverImgs + discoverFallbacks).toBeGreaterThanOrEqual(6);

  // Every rendered <img> thumbnail must have loaded cleanly (complete && naturalWidth > 0)
  const brokenDiscoverImgs = await page.evaluate(() => {
    const imgs = Array.from(document.querySelectorAll('[data-testid="event-thumbnail-image"]')) as HTMLImageElement[];
    return imgs.filter((img) => !img.complete || img.naturalWidth === 0).map((img) => img.src);
  });
  expect(brokenDiscoverImgs).toEqual([]);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24i_1_discover_thumbnails.png`, fullPage: false });

  // Open ReservationModal from Discover "Reserve Pass" & verify VenueView opens
  await page.getByRole("button", { name: /Reserve Pass/i }).first().click();
  await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible({ timeout: 10000 });
  await page.screenshot({ path: `${ARTIFACT_DIR}/24i_2_discover_reservation_modal.png`, fullPage: false });
  await page.getByRole("button", { name: "Close dialog" }).click();

  // 3. Audience Dashboard: verify all event cards, thumbnails, and intentional fallbacks
  await page.goto("http://localhost:3000/dashboard/audience", { waitUntil: "networkidle" });
  await expect(page.getByText("Echoes of the Ghats").first()).toBeVisible({ timeout: 10000 });
  await page.locator('[data-testid="event-thumbnail-image"]').first().scrollIntoViewIfNeeded();
  await page.waitForTimeout(500);

  const audImgs = await page.locator('[data-testid="event-thumbnail-image"]').count();
  const audFallbacks = await page.locator('[data-testid="event-thumbnail-fallback"]').count();
  expect(audImgs).toBeGreaterThanOrEqual(7);
  expect(audImgs + audFallbacks).toBeGreaterThanOrEqual(8);

  const brokenAudImgs = await page.evaluate(() => {
    const imgs = Array.from(document.querySelectorAll('[data-testid="event-thumbnail-image"]')) as HTMLImageElement[];
    return imgs.filter((img) => !img.complete || img.naturalWidth === 0).map((img) => img.src);
  });
  expect(brokenAudImgs).toEqual([]);
  await page.screenshot({ path: `${ARTIFACT_DIR}/24i_3_audience_dashboard_thumbnails.png`, fullPage: false });

  // 4. VenueView 24H Full Journey on evt-01 (Model 1: 164 seats)
  await page.goto("http://localhost:3000/dashboard/audience/events/evt-01", {
    waitUntil: "networkidle",
  });
  await expect(page.getByText("Select an available seat to preview its view from the stage.")).toBeVisible({
    timeout: 10000,
  });
  await page.getByRole("button", { name: "3D Digital Twin" }).click();
  const canvas3d = page.getByTestId("venueview-3d-canvas");
  await expect(canvas3d).toBeVisible({ timeout: 10000 });
  await page.waitForTimeout(500);

  // Pick a 3D seat -> auto POV -> Add This Seat
  const box = await canvas3d.boundingBox();
  expect(box).not.toBeNull();
  for (const [fx, fy] of [
    [0.45, 0.56],
    [0.55, 0.56],
    [0.42, 0.52],
    [0.58, 0.52],
  ]) {
    await page.mouse.click(box!.x + box!.width * fx, box!.y + box!.height * fy);
    await page.waitForTimeout(180);
    if ((await page.getByTestId("venueview-pov-inspection-card").count()) > 0) break;
  }
  await expect(canvas3d).toHaveAttribute("data-camera-mode", "seat_pov");
  const firstHeading = await page.getByTestId("pov-seat-heading").innerText();
  const firstCode = firstHeading.match(/(ORCH|CENT|SIDE-L|SIDE-R|BALC)-[A-Z0-9]+-\d+/)?.[0];
  expect(firstCode).toBeTruthy();
  await page.screenshot({ path: `${ARTIFACT_DIR}/24i_4_venueview_3d_auto_pov.png`, fullPage: false });

  await page.getByTestId("pov-add-seat-btn").click();
  await expect(canvas3d).toHaveAttribute("data-camera-mode", "orbit");
  await expect(page.getByTestId("review-selected-seats-btn")).toContainText("Review Selected Seats (1)");

  // Select second seat in 2D -> auto POV -> Add This Seat -> Review -> Continue to Booking -> Confirm
  await page.getByRole("button", { name: "2D Map" }).click();
  const secondAvail = page
    .locator(`[data-seat-status="available"][data-seat-code^="${firstCode!.split("-")[0]}-"]`)
    .first();
  const secondCode = await secondAvail.getAttribute("data-seat-code");
  await secondAvail.click();
  await expect(canvas3d).toHaveAttribute("data-camera-mode", "seat_pov", { timeout: 5000 });
  await expect(page.getByTestId("pov-seat-heading")).toContainText(secondCode!);
  await page.getByTestId("pov-add-seat-btn").click();

  await page.getByTestId("review-selected-seats-btn").click();
  await expect(page.getByTestId("venueview-review-panel")).toBeVisible();
  await page.getByTestId("venueview-review-panel").getByRole("button", { name: "Remove" }).first().click();
  await page.getByTestId("venueview-review-panel").getByRole("button", { name: "Continue to Booking" }).click();

  await expect(page.getByRole("button", { name: "Proceed to Checkout" })).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "Proceed to Checkout" }).click();
  await expect(page.getByText("Reservation Summary & Checkout")).toBeVisible({ timeout: 10000 });
  await page.getByLabel("Attendee Name").fill(`Audience 24I ${suffix}`);
  await page.getByLabel("Attendee Email").fill(email);
  await page.getByRole("button", { name: /Confirm Reservation/i }).click();
  await expect(page.getByText(/Reservation Confirmed/i)).toBeVisible({ timeout: 15000 });
  await page.screenshot({ path: `${ARTIFACT_DIR}/24i_5_booking_confirmed.png`, fullPage: false });

  // 5. Verify Model 2 (evt-02, 128 seats) and Model 3 (evt-08, 164 seats) load cleanly
  await page.goto("http://localhost:3000/dashboard/audience/events/evt-02", { waitUntil: "networkidle" });
  await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible({ timeout: 10000 });
  expect(await page.locator("[data-seat-id]").count()).toBeGreaterThanOrEqual(120);

  await page.goto("http://localhost:3000/dashboard/audience/events/evt-08", { waitUntil: "networkidle" });
  await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible({ timeout: 10000 });
  expect(await page.locator("[data-seat-id]").count()).toBeGreaterThanOrEqual(160);

  const non401FailedRequests = failedRequests.filter((r) => r.status !== 401);
  console.log(
    "TASK_24I_AUDIT:",
    JSON.stringify({
      apiEventCount: apiEvents.length,
      discoverImgs,
      discoverFallbacks,
      audImgs,
      audFallbacks,
      pageErrors,
      consoleErrors,
      non401FailedRequests,
      failedImages,
    })
  );

  expect(failedImages).toEqual([]);
  expect(pageErrors).toEqual([]);
  expect(consoleErrors).toEqual([]);
  expect(non401FailedRequests).toEqual([]);
});
