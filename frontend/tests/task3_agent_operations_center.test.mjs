import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';

const ROOT = path.resolve(import.meta.dirname, '..');

test('Task 3 Operations Center page exposes all required operational sections without chatbot-first UI', () => {
  const pagePath = path.join(ROOT, 'src/app/dashboard/operations/page.tsx');
  const src = fs.readFileSync(pagePath, 'utf8');

  const requiredTestIds = [
    'ops-execution-mode',
    'ops-agent-overview',
    'ops-event-controls',
    'ops-run-readiness-btn',
    'ops-run-curation-btn',
    'ops-run-civic-btn',
    'ops-execution-graph',
    'ops-execution-timeline',
    'ops-results-evidence',
    'ops-readiness-verdict',
    'ops-approval-center',
    'ops-journeys-view',
  ];

  for (const tid of requiredTestIds) {
    assert.ok(src.includes(`data-testid="${tid}"`), `Missing data-testid="${tid}" in operations/page.tsx`);
  }

  assert.ok(src.includes('FUTURE READY'), 'Operations page must explicitly label future-ready agents');
  assert.ok(src.includes('ACTIVE'), 'Operations page must explicitly label active agents');
  assert.ok(src.includes('deterministic_data_mode'), 'Operations page must surface deterministic_data_mode');
  assert.ok(src.includes('capabilities?.execution_mode'), 'Operations page must render backend execution_mode');
  assert.ok(src.includes('ops-schema-compat-notice'), 'Operations page must render 0016 schema compatibility notice');
  assert.ok(src.includes('ops-lifecycle-status'), 'Operations page must render lifecycle status badge');
  assert.ok(src.includes('ops-candidate-summary'), 'Operations page must render candidate readiness summary');
  assert.ok(src.includes('stage_ops_active_run_id'), 'Operations page must persist active run ID for refresh recovery');
  assert.ok(src.includes('Status temporarily unavailable'), 'Operations page must handle transient polling interruptions');
  assert.ok(src.includes('NO_APPLICATIONS_FOUND'), 'Operations page must handle NO_APPLICATIONS_FOUND');
  assert.ok(src.includes('Structured Readiness Findings'), 'Operations page must render structured findings');
  assert.ok(!src.includes('Ask me anything'), 'Operations Center must not be a generic chatbot');
});

test('Task 3 frontend API client and DashboardShell navigation wire /api/v3/operations and /dashboard/operations', () => {
  const apiSrc = fs.readFileSync(path.join(ROOT, 'src/services/api.ts'), 'utf8');
  assert.ok(apiSrc.includes('/api/v3/operations/overview'));
  assert.ok(apiSrc.includes('/api/v3/operations/events'));
  assert.ok(apiSrc.includes('/api/v3/operations/runs/'));
  assert.ok(apiSrc.includes('/api/v3/operations/approvals/'));
  assert.ok(apiSrc.includes('/api/v3/operations/journeys'));
  assert.ok(apiSrc.includes('idempotency_key'), 'API client must forward idempotency_key');
  assert.ok(apiSrc.includes('async_mode'), 'API client must support async_mode');

  const shellSrc = fs.readFileSync(path.join(ROOT, 'src/components/dashboard/DashboardShell.tsx'), 'utf8');
  assert.ok(shellSrc.includes('/dashboard/operations'));
  assert.ok(shellSrc.includes('Agent Operations'));
  assert.ok(shellSrc.includes('currentUser?.role === "organiser"'), 'DashboardShell must expose organiser navigation bar');
});

test('Task 3.7 Corrective Actions UI & API contracts render lifecycle, approval gates, verification, and reassessment', () => {
  const pageSrc = fs.readFileSync(path.join(ROOT, 'src/app/dashboard/operations/page.tsx'), 'utf8');
  assert.ok(pageSrc.includes('data-testid="ops-corrective-actions"'), 'Missing Corrective Actions section');
  assert.ok(pageSrc.includes('data-testid="ops-plan-corrective-btn"'), 'Missing Generate Corrective Plan button');
  assert.ok(pageSrc.includes('data-testid="ops-readiness-reassessment"'), 'Missing Updated Readiness Reassessment panel');
  assert.ok(pageSrc.includes('Approval Required'), 'Must distinguish approval-required actions');
  assert.ok(pageSrc.includes('Auto-Executable'), 'Must distinguish auto-executable actions');
  assert.ok(pageSrc.includes('handlePlanCorrectiveActions'), 'Must wire corrective plan handler');
  assert.ok(pageSrc.includes('handleExecuteCorrectiveAction'), 'Must wire corrective execute handler');
  assert.ok(pageSrc.includes('if (!selectedRunId || busyAction) return;'), 'Must guard against duplicate clicks');

  const apiSrc = fs.readFileSync(path.join(ROOT, 'src/services/api.ts'), 'utf8');
  assert.ok(apiSrc.includes('/corrective-actions/plan'), 'API client must expose planCorrectiveActions');
  assert.ok(apiSrc.includes('/corrective-actions/${actionId}/execute'), 'API client must expose executeCorrectiveAction');
});
