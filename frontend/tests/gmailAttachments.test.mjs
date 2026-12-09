import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const frontendRoot = path.resolve(__dirname, "..");

const commandPage = fs.readFileSync(
  path.join(frontendRoot, "src/app/dashboard/command/page.tsx"),
  "utf8"
);
const apiSource = fs.readFileSync(
  path.join(frontendRoot, "src/services/api.ts"),
  "utf8"
);

test("api.ts exposes createAgenticCommsDraft and removeAgenticCommsAttachment on /api/v3/agentic/comms", () => {
  assert.ok(apiSource.includes("createAgenticCommsDraft"));
  assert.ok(apiSource.includes("/api/v3/agentic/comms/messages"));
  assert.ok(apiSource.includes("removeAgenticCommsAttachment"));
});

test("Command Centre comms UI supports attachment selection, validation errors, preview, and removal without exposing storage paths", () => {
  assert.ok(commandPage.includes("Compose Correspondence Draft (with Secure MIME Attachments)"));
  assert.ok(commandPage.includes("handleDraftFilesSelected"));
  assert.ok(commandPage.includes("removeAgenticCommsAttachment"));
  assert.ok(commandPage.includes("Included Attachments"));
  assert.ok(!commandPage.includes("source_ref"));
});
