import { test, expect } from "@playwright/test";

test.describe("Task 22C: Interactive 2D Venue Viewer & Seat Selection", () => {
  test("audience opens event, selects section & seats, handles restricted seat, holds, and confirms booking", async ({
    page,
  }) => {
    const backendUrl = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
    const suffix = Math.random().toString(36).slice(2, 10);

    // 1. Register provider, organiser, and audience users
    const reg = async (role: string) => {
      const r = await page.request.post(`${backendUrl}/api/v3/auth/register`, {
        data: {
          name: `VV22C ${role} ${suffix}`,
          email: `vv22c-ui-${role}-${suffix}@example.test`,
          password: "Password123!",
          role,
        },
      });
      expect(r.status()).toBe(201);
      return r.json();
    };
    const prov = await reg("provider");
    const org = await reg("organiser");
    const aud = await reg("audience");

    // 2. Create venue, layout with stage + section + 2 available seats + 1 restricted seat, and publish
    const venueRes = await page.request.post(`${backendUrl}/api/v3/venues`, {
      headers: { Authorization: `Bearer ${prov.token}` },
      data: {
        name: `VV22C UI Hall ${suffix}`,
        venueType: "Concert Hall",
        location: { address: "15 Marina Rd", neighborhood: "Mylapore", city: "Chennai" },
        capacity: { seated: 100, standing: 0, formatted: "100 seated" },
        suitableCategories: ["Music"],
        amenities: ["Acoustic Shell"],
        availabilityNotice: "Open",
        availabilityStatus: "open_slots",
        host: { name: `VV22C provider ${suffix}`, role: "Venue Host", policy: "Standard" },
        imageUrl: "https://example.com/hall.jpg",
      },
    });
    expect(venueRes.status()).toBe(201);
    const venue = await venueRes.json();

    const layoutRes = await page.request.post(`${backendUrl}/api/v3/venueview/layouts`, {
      headers: { Authorization: `Bearer ${prov.token}` },
      data: { venue_id: venue.id, name: "UI Concert Map", admission_mode: "reserved_seating" },
    });
    expect(layoutRes.status()).toBe(201);
    const layout = await layoutRes.json();

    await page.request.post(`${backendUrl}/api/v3/venueview/layouts/${layout.id}/features`, {
      headers: { Authorization: `Bearer ${prov.token}` },
      data: {
        feature_type: "stage",
        name: "Main Stage",
        x_m: 0,
        y_m: 0,
        z_m: -6,
        dimensions_json: { width_m: 14, depth_m: 5, height_m: 1 },
      },
    });

    const secRes = await page.request.post(`${backendUrl}/api/v3/venueview/layouts/${layout.id}/sections`, {
      headers: { Authorization: `Bearer ${prov.token}` },
      data: {
        name: "Orchestra",
        code: "ORCH",
        admission_type: "reserved_seating",
        capacity: 3,
        default_price: "500.00",
        position_json: { x: 0, y: 0, z: 3 },
        dimensions_json: { width_m: 12, depth_m: 8, height_m: 3 },
      },
    });
    const sec = await secRes.json();

    const rowRes = await page.request.post(`${backendUrl}/api/v3/venueview/layouts/${layout.id}/rows`, {
      headers: { Authorization: `Bearer ${prov.token}` },
      data: { section_id: sec.id, row_label: "A", row_order: 1 },
    });
    const row = await rowRes.json();

    for (const [lbl, x, restricted] of [
      ["1", -1.5, false],
      ["2", 0, false],
      ["3", 1.5, true],
    ] as const) {
      await page.request.post(`${backendUrl}/api/v3/venueview/layouts/${layout.id}/seats`, {
        headers: { Authorization: `Bearer ${prov.token}` },
        data: {
          section_id: sec.id,
          row_id: row.id,
          seat_label: lbl,
          seat_code: `ORCH-A-${lbl}`,
          x_m: x,
          y_m: 0,
          z_m: 3,
          restricted_view: restricted,
        },
      });
    }

    const pubRes = await page.request.post(`${backendUrl}/api/v3/venueview/layouts/${layout.id}/publish`, {
      headers: { Authorization: `Bearer ${prov.token}` },
    });
    expect(pubRes.status()).toBe(200);

    // 3. Create Model 1 event & associate layout
    const evRes = await page.request.post(`${backendUrl}/api/v3/events`, {
      headers: { Authorization: `Bearer ${org.token}` },
      data: {
        title: `VV22C Live Concert ${suffix}`,
        performerName: "Ensemble Stage",
        performerHandle: `@ens-${suffix}`,
        artForm: "Music",
        subGenre: "Classical",
        date: "2026-12-28",
        time: "19:30",
        venueId: venue.id,
        venueName: venue.name,
        neighborhood: "Mylapore",
        city: "Chennai",
        totalSeats: 3,
        priceLabel: "₹500",
        imageUrl: "https://example.com/ev.jpg",
        description: "Live Concert with VenueView seating",
        eventModel: "model_1_commercial",
        ticketingType: "paid_pass",
        causePercentage: 70,
        performerPercentage: 15,
        venuePercentage: 15,
      },
    });
    expect(evRes.status()).toBe(201);
    const ev = await evRes.json();

    const assocRes = await page.request.post(
      `${backendUrl}/api/v3/venueview/events/${ev.id}/associate-layout/${layout.id}`,
      { headers: { Authorization: `Bearer ${org.token}` } }
    );
    expect(assocRes.status()).toBe(200);

    // 4. Authenticate as audience & open /dashboard/audience/events/[id]
    await page.goto("/login");
    await page.evaluate(
      ({ token, user }) => {
        localStorage.setItem("stage_auth_token", token);
        localStorage.setItem("stage_v3_auth_token", token);
        localStorage.setItem("stage_current_user", JSON.stringify(user));
      },
      { token: aud.token, user: aud.user }
    );
    await page.goto(`/dashboard/audience/events/${ev.id}`);

    await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible({ timeout: 15000 });
    await expect(page.getByText("Orchestra (ORCH)")).toBeVisible();

    // Verify restricted seat ORCH-A-3 is non-selectable
    const restrictedCheckbox = page.locator("label", { hasText: "ORCH-A-3" }).locator("input");
    await expect(restrictedCheckbox).toBeDisabled();

    // Select ORCH-A-1 and ORCH-A-2 via accessible selector & hold them
    await page.locator("label", { hasText: "ORCH-A-1" }).locator("input").check();
    await page.locator("label", { hasText: "ORCH-A-2" }).locator("input").check();
    await page.getByRole("button", { name: "Hold 2 Selected Seat(s)" }).click();

    await expect(page.getByText(/Active Hold: 2 pass\(es\)/)).toBeVisible({ timeout: 10000 });
    await page.getByRole("button", { name: "Proceed to Checkout" }).click();

    await page.screenshot({
      path: "../docs/screenshots/venueview-audience-selection.png",
      fullPage: true,
    });

    // 5. Confirm reservation & verify digital passes issued
    await page.getByRole("button", { name: "Confirm Reservation" }).click();
    await expect(page.getByText(/Reservation Confirmed/)).toBeVisible({ timeout: 15000 });
    await expect(page.getByText(/Issued 2 digital pass\(es\)/)).toBeVisible();

    await page.screenshot({
      path: "../docs/screenshots/venueview-audience-confirmed.png",
      fullPage: true,
    });
  });
});
