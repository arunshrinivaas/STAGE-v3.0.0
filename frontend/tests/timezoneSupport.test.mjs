import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const frontendRoot = path.resolve(__dirname, "..");

const settingsModal = fs.readFileSync(
  path.join(frontendRoot, "src/components/settings/SettingsModal.tsx"),
  "utf8"
);
const typesSource = fs.readFileSync(
  path.join(frontendRoot, "src/types/index.ts"),
  "utf8"
);

test("UserSettings type includes optional IANA timezone field", () => {
  assert.match(typesSource, /timezone\?:\s*string/);
});

test("SettingsModal renders IANA timezone selector and persists via updateUserSettings", () => {
  assert.ok(settingsModal.includes("Preferred IANA Timezone"));
  assert.ok(settingsModal.includes("Asia/Kolkata"));
  assert.ok(settingsModal.includes("America/New_York"));
  assert.ok(settingsModal.includes("Europe/London"));
  assert.ok(settingsModal.includes("updateUserSettings({ timezone: nextTz })"));
});
