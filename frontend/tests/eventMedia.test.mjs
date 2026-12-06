import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";

function loadTsModule(relPath) {
  const tsPath = path.resolve(relPath);
  const tsSource = fs.readFileSync(tsPath, "utf8");
  const jsOutput = ts.transpileModule(tsSource, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const mod = { exports: {} };
  const fn = new Function("exports", "module", "require", jsOutput);
  fn(mod.exports, mod, (id) => {
    throw new Error(`Unexpected import: ${id}`);
  });
  return mod.exports;
}

const eventMedia = loadTsModule("src/lib/eventMedia.ts");

test("validateEventImageUrl rejects empty, unsafe, malformed, and placeholder URLs", () => {
  eventMedia.clearFailedEventImagesForTest();
  assert.equal(eventMedia.validateEventImageUrl("").isValid, false);
  assert.equal(eventMedia.validateEventImageUrl(null).reason, "missing_url");
  assert.equal(eventMedia.validateEventImageUrl("javascript:alert(1)").isValid, false);
  assert.equal(eventMedia.validateEventImageUrl("not a url").reason, "malformed_url");
  assert.equal(eventMedia.validateEventImageUrl("https://example.com/ev.jpg").reason, "placeholder_host");
  assert.equal(eventMedia.validateEventImageUrl("/images/events/evt-01-sitar-cello.svg").isValid, true);
  assert.equal(eventMedia.validateEventImageUrl("https://cdn.stage.local/img.jpg").isValid, true);
});

test("markEventImageFailed prevents repeated failed image requests", () => {
  eventMedia.clearFailedEventImagesForTest();
  const badUrl = "https://cdn.broken.local/missing.png";
  assert.equal(eventMedia.validateEventImageUrl(badUrl).isValid, true);
  eventMedia.markEventImageFailed(badUrl);
  const recheck = eventMedia.validateEventImageUrl(badUrl);
  assert.equal(recheck.isValid, false);
  assert.equal(recheck.reason, "previously_failed");
});

test("all seeded local event thumbnails exist on disk under public/images/events", () => {
  const expected = [
    "evt-01-sitar-cello.svg",
    "evt-02-kathak.svg",
    "evt-03-monologues.svg",
    "evt-04-spoken-word.svg",
    "evt-05-brass-fanfare.svg",
    "evt-06-midnight-raga.svg",
    "evt-07-acoustic-cypher.svg",
    "evt-08-sitar-schools.svg",
    "evt-val-01-showcase.svg",
  ];
  for (const file of expected) {
    const fullPath = path.resolve("public/images/events", file);
    assert.ok(fs.existsSync(fullPath), `Missing local event thumbnail: ${fullPath}`);
  }
});
