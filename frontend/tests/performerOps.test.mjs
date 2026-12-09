import test from "node:test";
import assert from "node:assert/strict";

import { getPerformerApplicationBadgeMeta } from "../src/lib/performerOpsStatus.ts";

test("performer ops status badges distinguish recommendation, draft, approval, submitted, and accepted", () => {
  assert.equal(getPerformerApplicationBadgeMeta("DISCOVERED").stageKind, "recommendation");
  assert.equal(getPerformerApplicationBadgeMeta("DRAFT_PREPARED").stageKind, "draft_prepared");
  assert.equal(getPerformerApplicationBadgeMeta("AWAITING_APPROVAL").stageKind, "awaiting_approval");
  assert.equal(getPerformerApplicationBadgeMeta("SUBMITTED").stageKind, "submitted");
  assert.equal(getPerformerApplicationBadgeMeta("ACCEPTED").stageKind, "accepted");
  assert.equal(getPerformerApplicationBadgeMeta("WITHDRAWN").stageKind, "terminal_negative");
});
