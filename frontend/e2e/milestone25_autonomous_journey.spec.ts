import { test, expect } from "@playwright/test";

const ARTIFACT_DIR =
  "/Users/arun/.gemini/antigravity/brain/29171cf0-2626-4aef-9aa6-ef6ddf96e308/scratch";

test("Milestone 25: Post-booking Autonomous Event Journey approval, execution & workspace", async ({
  page,
}) => {
  test.setTimeout(120000);
  await page.setViewportSize({ width: 1440, height: 900 });

  const suffix = Math.random().toString(36).slice(2, 8);
  const email = `aud-m25-${suffix}@example.test`;
  const password = "Password123!";

  const regRes = await page.request.post("http://localhost:8000/api/v3/auth/register", {
    data: { name: `Audience M25 ${suffix}`, email, password, role: "audience" },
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

  // 1. Confirm a booking on evt-01 via VenueView
  await page.goto("http://localhost:3000/dashboard/audience/events/evt-01", {
    waitUntil: "networkidle",
  });
  await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible({ timeout: 10000 });

  const availSeat = page.locator('[data-seat-status="available"]').first();
  await availSeat.click();
  await expect(page.getByTestId("pov-add-seat-btn")).toBeVisible({ timeout: 5000 });
  await page.getByTestId("pov-add-seat-btn").click();

  await page.getByRole("button", { name: /Continue to Booking/i }).click();
  await expect(page.getByRole("button", { name: "Proceed to Checkout" })).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "Proceed to Checkout" }).click();

  await page.getByLabel("Attendee Name").fill(`Audience M25 ${suffix}`);
  await page.getByLabel("Attendee Email").fill(email);
  await page.getByRole("button", { name: /Confirm Reservation/i }).click();
  await expect(page.getByText(/Reservation Confirmed/i)).toBeVisible({ timeout: 15000 });

  // 2. Consolidated Autonomous Journey Approval appears automatically!
  const journeyPanel = page.getByTestId("autonomous-journey-panel");
  await expect(journeyPanel).toBeVisible({ timeout: 10000 });
  await expect(journeyPanel).toContainText("Your booking is confirmed. STAGE has prepared your event itinerary.");
  await expect(journeyPanel).toContainText("macOS Calendar");
  await expect(journeyPanel).toContainText("macOS Reminders");
  await expect(journeyPanel).toContainText("macOS Notes");
  await expect(journeyPanel).toContainText("Apple Maps");
  await expect(journeyPanel).toContainText("Gmail");
  await page.screenshot({ path: `${ARTIFACT_DIR}/m25_1_post_booking_approval.png`, fullPage: false });

  // 3. Single consolidated approval executes the plan
  await page.getByTestId("journey-approve-all-btn").click();
  await expect(page.getByTestId("journey-status-badge")).not.toHaveText("AWAITING APPROVAL", {
    timeout: 10000,
  });
  await expect(journeyPanel).toContainText("COMPLETED");
  await page.screenshot({ path: `${ARTIFACT_DIR}/m25_2_after_approve_execute.png`, fullPage: false });

  // 4. Open Autonomous Journeys workspace tab on Audience Dashboard
  await page.goto("http://localhost:3000/dashboard/audience", { waitUntil: "networkidle" });
  await page.getByRole("button", { name: "Autonomous Journeys" }).click();
  await expect(page.getByRole("heading", { name: "Autonomous Event Journeys" })).toBeVisible({
    timeout: 10000,
  });
  await expect(page.getByTestId("autonomous-journey-panel").first()).toBeVisible({ timeout: 10000 });
  await page.screenshot({ path: `${ARTIFACT_DIR}/m25_3_audience_journeys_tab.png`, fullPage: false });
});
