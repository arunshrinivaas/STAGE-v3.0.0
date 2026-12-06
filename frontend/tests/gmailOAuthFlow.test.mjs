import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const gmailOAuthPath = path.join(__dirname, '..', 'src', 'lib', 'gmailOAuth.ts');
const callbackPagePath = path.join(__dirname, '..', 'src', 'app', 'auth', 'gmail', 'callback', 'page.tsx');
const journeyPanelPath = path.join(__dirname, '..', 'src', 'components', 'journeys', 'AutonomousJourneyPanel.tsx');
const commandPagePath = path.join(__dirname, '..', 'src', 'app', 'dashboard', 'command', 'page.tsx');

test('Canonical Gmail OAuth helper defines /auth/gmail/callback and origin-based URI', () => {
  const src = fs.readFileSync(gmailOAuthPath, 'utf8');
  assert.match(src, /CANONICAL_GMAIL_CALLBACK_PATH\s*=\s*"\/auth\/gmail\/callback"/);
  assert.match(src, /DEFAULT_GMAIL_RETURN_PATH\s*=\s*"\/dashboard\/audience"/);
  assert.match(src, /\$\{baseOrigin\}\$\{CANONICAL_GMAIL_CALLBACK_PATH\}/);
  assert.match(src, /!raw\.startsWith\("\/"\)\s*\|\|\s*raw\.startsWith\("\/\/"\)\s*\|\|\s*raw\.includes\("\\\\"\)/);
  assert.match(src, /parsed\.pathname === CANONICAL_GMAIL_CALLBACK_PATH/);
  assert.match(src, /SENSITIVE_OAUTH_PARAMS/);
});

test('All Gmail OAuth entry points use initiateGmailOAuth and have no per-page redirectUri', () => {
  const journeyPanel = fs.readFileSync(journeyPanelPath, 'utf8');
  const commandPage = fs.readFileSync(commandPagePath, 'utf8');
  const callbackPage = fs.readFileSync(callbackPagePath, 'utf8');

  assert.match(journeyPanel, /import\s*\{\s*initiateGmailOAuth\s*\}\s*from\s*"@\/lib\/gmailOAuth"/);
  assert.match(journeyPanel, /await initiateGmailOAuth\(\)/);
  assert.doesNotMatch(journeyPanel, /window\.location\.pathname/);
  assert.doesNotMatch(journeyPanel, /completeGmailOAuth/);

  assert.match(commandPage, /import\s*\{\s*initiateGmailOAuth\s*\}\s*from\s*"@\/lib\/gmailOAuth"/);
  assert.match(commandPage, /await initiateGmailOAuth\(\{\s*returnPath:\s*"\/dashboard\/command"\s*\}\)/);
  assert.doesNotMatch(commandPage, /startGmailOAuth/);

  assert.match(callbackPage, /getCanonicalGmailRedirectUri/);
  assert.match(callbackPage, /consumeGmailOAuthReturnPath/);
  assert.match(callbackPage, /window\.history\.replaceState\(\{\},\s*"",\s*CANONICAL_GMAIL_CALLBACK_PATH\)/);
  assert.match(callbackPage, /api\s*\.completeGmailOAuth\(\{\s*code,\s*redirectUri,\s*state\s*\}\)/);
});

test('All UI entry points (Audience Dashboard, Event Details, ReservationModal) render AutonomousJourneyPanel', () => {
  const audDash = fs.readFileSync(path.join(__dirname, '..', 'src', 'app', 'dashboard', 'audience', 'page.tsx'), 'utf8');
  const evtPage = fs.readFileSync(path.join(__dirname, '..', 'src', 'app', 'dashboard', 'audience', 'events', '[id]', 'page.tsx'), 'utf8');
  const resModal = fs.readFileSync(path.join(__dirname, '..', 'src', 'components', 'ui', 'ReservationModal.tsx'), 'utf8');

  assert.match(audDash, /<AutonomousJourneyPanel/);
  assert.match(evtPage, /<AutonomousJourneyPanel/);
  assert.match(resModal, /<AutonomousJourneyPanel/);
});
