import test from "node:test";
import assert from "node:assert/strict";

import { getCivicStatusMeta } from "../src/lib/civicStatus.ts";

test("civic status metadata distinguishes AI recommendation, draft, approval, submission, and manual action", () => {
  const aiRec = getCivicStatusMeta("READY_FOR_REVIEW");
  assert.equal(aiRec.stageKind, "ai_recommendation");

  const draft = getCivicStatusMeta("PREPARED");
  assert.equal(draft.stageKind, "draft_prepared");

  const awaiting = getCivicStatusMeta("AWAITING_ORGANISER_APPROVAL");
  assert.equal(awaiting.stageKind, "awaiting_approval");

  const submitted = getCivicStatusMeta("SUBMITTED");
  assert.equal(submitted.stageKind, "submitted");

  const ack = getCivicStatusMeta("ACKNOWLEDGED");
  assert.equal(ack.stageKind, "acknowledged");

  const approved = getCivicStatusMeta("APPROVED");
  assert.equal(approved.stageKind, "approved");

  const manual = getCivicStatusMeta("MANUAL_ACTION_REQUIRED");
  assert.equal(manual.stageKind, "manual_action_required");
});
