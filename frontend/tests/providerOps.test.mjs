import test from "node:test";
import assert from "node:assert/strict";

import { getBookingRequestBadgeMeta, getComplianceBadgeMeta } from "../src/lib/providerOpsStatus.ts";

test("provider ops status badges distinguish request, provisional, approval, confirmed, and unverified compliance", () => {
  assert.equal(getBookingRequestBadgeMeta("REQUESTED").kind, "recommendation");
  assert.equal(getBookingRequestBadgeMeta("PROVISIONAL").kind, "pending_approval");
  assert.equal(getBookingRequestBadgeMeta("AWAITING_PROVIDER_APPROVAL").kind, "pending_approval");
  assert.equal(getBookingRequestBadgeMeta("CONFIRMED").kind, "confirmed");
  assert.equal(getBookingRequestBadgeMeta("CANCELLED").kind, "cancelled");

  assert.equal(getComplianceBadgeMeta("UNVERIFIED").kind, "warning");
  assert.equal(getComplianceBadgeMeta("VERIFIED").kind, "verified");
  assert.equal(getComplianceBadgeMeta("EXPIRED").kind, "warning");
});
