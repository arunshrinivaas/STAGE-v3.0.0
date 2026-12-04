import { test, expect } from "@playwright/test";
import {
  canonicalToThree,
  computeSeatCameraAndSightline,
  resolveStageTarget,
  validateGlbAssetUri,
} from "../src/lib/venueview/spatial3d";

test.describe("Task 22D: VenueView 3D Digital Twin", () => {
  test("3D coordinate transform, asset URI safety, and sightline calculations are deterministic", () => {
    const p = canonicalToThree(2.5, 1.2, 6.0, { offset_x: 1, offset_y: 0, offset_z: -1, scale: 1 });
    expect(p).toEqual({ x: 3.5, y: 1.2, z: 5.0 });

    expect(validateGlbAssetUri(null).isLoadable).toBe(false);
    expect(
      validateGlbAssetUri({
        id: "a1",
        layout_version_id: "l1",
        asset_type: "shell_mesh",
        storage_uri: "s3://bucket/venue.glb",
        format: "glb",
        size_bytes: 1000,
        checksum_sha256: "a".repeat(64),
        asset_version: "1.0.0",
        created_at: "",
      }).isLoadable
    ).toBe(false);
    expect(
      validateGlbAssetUri({
        id: "a2",
        layout_version_id: "l1",
        asset_type: "shell_mesh",
        storage_uri: "/assets/hall.glb",
        format: "glb",
        size_bytes: 1000,
        checksum_sha256: "a".repeat(64),
        asset_version: "1.0.0",
        created_at: "",
      }).isLoadable
    ).toBe(true);

    const stageTarget = resolveStageTarget([]);
    expect(stageTarget.hasExplicitStage).toBe(false);
    expect(stageTarget.target).toEqual({ x: 0, y: 1.0, z: 0 });

    const sight = computeSeatCameraAndSightline(
      { x_m: 0, y_m: 0, z_m: 10, yaw_deg: 0, restricted_view: false },
      []
    );
    expect(sight.eyePosition).toEqual({ x: 0, y: 1.15, z: 10 });
    expect(sight.isApproximate).toBe(true);
    expect(sight.distanceMeters).toBeGreaterThan(9.9);
  });

  test("audience switches to 3D, navigates, selects seat, inspects sightline, and syncs back to 2D", async ({
    page,
  }) => {
    const backendUrl = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
    const suffix = Math.random().toString(36).slice(2, 10);

    const reg = async (role: string) => {
      const r = await page.request.post(`${backendUrl}/api/v3/auth/register`, {
        data: {
          name: `VV22D ${role} ${suffix}`,
          email: `vv22d-${role}-${suffix}@example.test`,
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

    const venue = await (
      await page.request.post(`${backendUrl}/api/v3/venues`, {
        headers: { Authorization: `Bearer ${prov.token}` },
        data: {
          name: `VV22D 3D Hall ${suffix}`,
          venueType: "Concert Hall",
          location: { address: "20 Marina Rd", neighborhood: "Mylapore", city: "Chennai" },
          capacity: { seated: 100, standing: 0, formatted: "100 seated" },
          suitableCategories: ["Music"],
          amenities: ["Acoustic Shell"],
          availabilityNotice: "Open",
          availabilityStatus: "open_slots",
          host: { name: `VV22D prov`, role: "Venue Host", policy: "Standard" },
          imageUrl: "https://example.com/hall.jpg",
        },
      })
    ).json();

    const layout = await (
      await page.request.post(`${backendUrl}/api/v3/venueview/layouts`, {
        headers: { Authorization: `Bearer ${prov.token}` },
        data: { venue_id: venue.id, name: "3D Twin Map", admission_mode: "reserved_seating" },
      })
    ).json();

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

    const sec = await (
      await page.request.post(`${backendUrl}/api/v3/venueview/layouts/${layout.id}/sections`, {
        headers: { Authorization: `Bearer ${prov.token}` },
        data: {
          name: "Orchestra",
          code: "ORCH",
          admission_type: "reserved_seating",
          capacity: 2,
          default_price: "500.00",
          position_json: { x: 0, y: 0, z: 3 },
          dimensions_json: { width_m: 12, depth_m: 8, height_m: 3 },
        },
      })
    ).json();

    const row = await (
      await page.request.post(`${backendUrl}/api/v3/venueview/layouts/${layout.id}/rows`, {
        headers: { Authorization: `Bearer ${prov.token}` },
        data: { section_id: sec.id, row_label: "A", row_order: 1 },
      })
    ).json();

    for (const [lbl, x] of [
      ["1", -1.2],
      ["2", 1.2],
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
        },
      });
    }

    await page.request.post(`${backendUrl}/api/v3/venueview/layouts/${layout.id}/publish`, {
      headers: { Authorization: `Bearer ${prov.token}` },
    });

    const ev = await (
      await page.request.post(`${backendUrl}/api/v3/events`, {
        headers: { Authorization: `Bearer ${org.token}` },
        data: {
          title: `VV22D 3D Concert ${suffix}`,
          performerName: "Stage Ensemble",
          performerHandle: `@ens22d-${suffix}`,
          artForm: "Music",
          subGenre: "Classical",
          date: "2026-12-29",
          time: "19:30",
          venueId: venue.id,
          venueName: venue.name,
          neighborhood: "Mylapore",
          city: "Chennai",
          totalSeats: 2,
          priceLabel: "₹500",
          imageUrl: "https://example.com/ev.jpg",
          description: "3D Digital Twin Event",
          eventModel: "model_1_commercial",
          ticketing_type: "paid_pass",
          causePercentage: 70,
          performerPercentage: 15,
          venuePercentage: 15,
        },
      })
    ).json();

    await page.request.post(`${backendUrl}/api/v3/venueview/events/${ev.id}/associate-layout/${layout.id}`, {
      headers: { Authorization: `Bearer ${org.token}` },
    });

    // Authenticate & open event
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

    // Switch to 3D Digital Twin
    await page.getByRole("button", { name: "3D Digital Twin" }).click();
    await expect(page.getByTestId("venueview-3d-canvas")).toBeVisible({ timeout: 10000 });
    await expect(page.getByTestId("venueview-3d-source-badge")).toContainText("Procedural 3D Fallback");

    // Select ORCH-A-1 via shared accessible selector and inspect 3D seat sightline
    await page.locator("label", { hasText: "ORCH-A-1" }).locator("input").check();
    await page.getByRole("button", { name: "Inspect Seat Sightline" }).click();
    await expect(page.getByTestId("venueview-sightline-info")).toContainText("Approximate geometric sightline");

    await page.screenshot({
      path: "../docs/screenshots/venueview-3d-digital-twin.png",
      fullPage: true,
    });

    // Camera navigation controls
    await page.getByRole("button", { name: "Focus Section" }).click();
    await page.getByRole("button", { name: "Fit Venue" }).click();

    // Switch back to 2D Map -> ORCH-A-1 remains selected and ready to hold
    await page.getByRole("button", { name: "2D Map" }).click();
    await expect(page.getByTestId("venueview-audience-canvas")).toBeVisible();
    await expect(page.locator("label", { hasText: "ORCH-A-1" }).locator("input")).toBeChecked();
    await page.getByRole("button", { name: "Hold 1 Selected Seat(s)" }).click();
    await expect(page.getByText(/Active Hold: 1 pass\(es\)/)).toBeVisible({ timeout: 10000 });

    await page.screenshot({
      path: "../docs/screenshots/venueview-3d-to-2d-sync.png",
      fullPage: true,
    });
  });
});
