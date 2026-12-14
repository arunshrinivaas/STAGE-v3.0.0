"use client";

import React, { useCallback, useEffect, useState } from "react";
import { api } from "@/services/api";
import { useStageStore } from "@/context/StageStoreContext";
import { ShieldCheckIcon, SparklesIcon, CheckCircleIcon, ClockIcon } from "@/components/ui/Icons";

const RUN_STATUS_BADGE: Record<string, string> = {
  PENDING: "bg-slate-100 text-slate-700 border-slate-300",
  PLANNING: "bg-amber-50 text-amber-800 border-amber-200",
  READY: "bg-blue-50 text-blue-800 border-blue-200",
  RUNNING: "bg-indigo-50 text-indigo-800 border-indigo-200",
  WAITING_FOR_DEPENDENCY: "bg-purple-50 text-purple-800 border-purple-200",
  REQUIRES_APPROVAL: "bg-[#C85A32]/10 text-[#C85A32] border-[#C85A32]/30",
  COMPLETED: "bg-emerald-50 text-emerald-800 border-emerald-200",
  PARTIALLY_COMPLETED: "bg-orange-50 text-orange-800 border-orange-200",
  BLOCKED: "bg-amber-100 text-amber-900 border-amber-300",
  FAILED: "bg-red-50 text-red-700 border-red-200",
  CANCELLED: "bg-slate-100 text-slate-500 border-slate-200",
};

const ACTIVE_TASK_STATUSES = new Set(["SUBMITTED", "PLANNING", "READY", "RUNNING", "VERIFYING"]);
const OPS_STORAGE_KEY = "stage_ops_active_run_id";

function deriveLifecycleLabel(status?: string, pollUnavailable?: boolean): string {
  if (pollUnavailable) return "Status temporarily unavailable";
  if (!status || status === "SUBMITTED" || status === "PLANNING" || status === "READY") return "Queued";
  if (status === "RUNNING" || status === "VERIFYING") return "Running";
  if (status === "COMPLETED") return "Completed";
  if (status === "FAILED") return "Failed";
  return status;
}

const VERDICT_BADGE: Record<string, string> = {
  GO: "bg-emerald-100 text-emerald-900 border-emerald-300",
  CONDITIONAL: "bg-amber-100 text-amber-900 border-amber-300",
  "NO-GO": "bg-red-100 text-red-900 border-red-300",
};

export default function AgentOperationsCenterPage() {
  const { currentUser } = useStageStore();
  const [overview, setOverview] = useState<any | null>(null);
  const [events, setEvents] = useState<any[]>([]);
  const [selectedEventId, setSelectedEventId] = useState<string>("");
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [runDetail, setRunDetail] = useState<any | null>(null);
  const [journeys, setJourneys] = useState<any[]>([]);
  const [activeTab, setActiveTab] = useState<"operations" | "approvals" | "journeys">("operations");
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [expandedActionId, setExpandedActionId] = useState<string | null>(null);
  const [pollUnavailable, setPollUnavailable] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [ov, evts, jrn] = await Promise.all([
        api.getOperationsOverview(25),
        api.getOperationsEvents(),
        api.getOperationsJourneys().catch(() => []),
      ]);
      setOverview(ov);
      setEvents(Array.isArray(evts) ? evts : []);
      setJourneys(Array.isArray(jrn) ? jrn : []);
      if (Array.isArray(evts) && evts.length > 0) {
        setSelectedEventId((prev) => (prev && evts.some((e) => e.id === prev) ? prev : evts[0].id));
      }
      let storedRunId: string | null = null;
      if (typeof window !== "undefined") {
        try {
          storedRunId = sessionStorage.getItem(OPS_STORAGE_KEY);
        } catch {
          storedRunId = null;
        }
      }
      const firstRunId = ov?.recent_runs?.[0]?.id || null;
      const targetRunId = storedRunId || firstRunId;
      if (targetRunId) {
        setSelectedRunId((prev) => prev || targetRunId);
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "Unable to load Agent Operations Center.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (!selectedRunId) {
      setRunDetail(null);
      return;
    }
    if (typeof window !== "undefined") {
      try {
        sessionStorage.setItem(OPS_STORAGE_KEY, selectedRunId);
      } catch {
        // ignore storage errors
      }
    }
    let cancelled = false;
    api
      .getOperationsRunDetail(selectedRunId)
      .then((d) => {
        if (!cancelled) {
          setRunDetail(d);
          setPollUnavailable(false);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setPollUnavailable(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedRunId]);

  // Poll persisted task status while execution is active
  const currentTaskStatus = runDetail?.task?.status;
  const isRunActive = Boolean(currentTaskStatus && ACTIVE_TASK_STATUSES.has(currentTaskStatus));

  useEffect(() => {
    if (!selectedRunId || !isRunActive) return;
    let cancelled = false;
    const timer = setInterval(async () => {
      try {
        const updated = await api.getOperationsRunDetail(selectedRunId);
        if (cancelled) return;
        setRunDetail(updated);
        setPollUnavailable(false);
        if (!ACTIVE_TASK_STATUSES.has(updated?.task?.status)) {
          clearInterval(timer);
          await loadAll();
        }
      } catch {
        if (!cancelled) {
          // Transient poll failure: keep polling, never create duplicate run
          setPollUnavailable(true);
        }
      }
    }, 1200);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [selectedRunId, isRunActive, loadAll]);

  const handleStartRun = async (
    runType: "readiness_assessment" | "performer_curation" | "civic_compliance"
  ) => {
    if (!selectedEventId || busyAction || isRunActive) return;
    setBusyAction(runType);
    setErrorMsg(null);
    setPollUnavailable(false);
    const idempotencyKey =
      typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
        ? `ops-${runType}-${selectedEventId}-${crypto.randomUUID()}`
        : `ops-${runType}-${selectedEventId}-${Date.now()}`;
    try {
      const detail = await api.runEventOperations(selectedEventId, runType, {
        idempotencyKey,
        asyncMode: true,
      });
      setRunDetail(detail);
      const tid = detail?.task?.id || null;
      setSelectedRunId(tid);
      if (tid && typeof window !== "undefined") {
        try {
          sessionStorage.setItem(OPS_STORAGE_KEY, tid);
        } catch {
          // ignore
        }
      }
      if (!ACTIVE_TASK_STATUSES.has(detail?.task?.status)) {
        await loadAll();
      }
    } catch (err: any) {
      // Never assume backend failed if request timed out; recover latest persisted run
      setErrorMsg(err?.message || `Failed to submit ${runType}. Checking persisted status...`);
      await loadAll();
    } finally {
      setBusyAction(null);
    }
  };

  const handlePlanCorrectiveActions = async () => {
    if (!selectedRunId || busyAction) return;
    setBusyAction("plan_corrective");
    setErrorMsg(null);
    const idempotencyKey =
      typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
        ? `ca-plan-${selectedRunId}-${crypto.randomUUID()}`
        : `ca-plan-${selectedRunId}-${Date.now()}`;
    try {
      await api.planCorrectiveActions(selectedRunId, idempotencyKey);
      const refreshed = await api.getOperationsRunDetail(selectedRunId);
      setRunDetail(refreshed);
      await loadAll();
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to generate corrective-action plan.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleExecuteCorrectiveAction = async (actionId: string) => {
    if (!selectedRunId || busyAction) return;
    setBusyAction(`exec_${actionId}`);
    setErrorMsg(null);
    try {
      await api.executeCorrectiveAction(selectedRunId, actionId);
      const refreshed = await api.getOperationsRunDetail(selectedRunId);
      setRunDetail(refreshed);
      await loadAll();
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to execute corrective action.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleDecision = async (approvalId: string, approved: boolean) => {
    setBusyAction(approvalId);
    setErrorMsg(null);
    try {
      await api.decideOperationsApproval(
        approvalId,
        approved,
        approved ? "Approved in Agent Operations Center." : "Rejected in Agent Operations Center."
      );
      await loadAll();
      if (selectedRunId) {
        const refreshed = await api.getOperationsRunDetail(selectedRunId);
        setRunDetail(refreshed);
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "Approval decision failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const isAuthorized = currentUser?.role === "organiser" || currentUser?.role === "admin";
  const agents = overview?.agents || [];
  const capabilities = overview?.capabilities || {};
  const metrics = overview?.metrics || {};
  const pendingApprovals = overview?.pending_approvals || [];

  const opsAssessStep = (runDetail?.steps || []).find((s: any) => s.action_category === "event_operations_assessment");
  const synthStep = (runDetail?.steps || []).find((s: any) => s.action_category === "readiness_synthesis");
  const curationStep = (runDetail?.steps || []).find((s: any) => s.action_category === "performer_curation");
  const civicStep = (runDetail?.steps || []).find((s: any) => s.action_category === "civic_compliance");

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      {/* Header */}
      <div className="bg-white border border-[#E8E5DC] rounded-2xl p-5 flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="inline-flex items-center gap-2 text-[11px] font-bold uppercase tracking-wider text-[#C85A32]">
            <ShieldCheckIcon size={14} />
            <span>STAGE Event Operations</span>
          </div>
          <h1 className="font-editorial text-2xl sm:text-3xl font-bold text-[#191817] mt-1">
            Event Readiness &amp; Operations
          </h1>
          <p className="text-xs text-[#6B655B] mt-1">
            Review event readiness, performer recommendations, compliance checks, and pending approvals.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <details className="relative">
            <summary className="cursor-pointer list-none px-3 py-1.5 rounded-full border border-[#D6CFC2] bg-[#FAF8F4] text-[#6B655B] hover:text-[#191817] font-medium">
              System Diagnostics
            </summary>
            <div className="absolute right-0 mt-2 w-72 z-20 rounded-xl border border-[#E8E5DC] bg-white p-3 shadow-lg space-y-1.5 text-[11px]">
              <div data-testid="ops-execution-mode" className="font-mono text-[#191817]">
                Mode: {capabilities?.execution_mode || "deterministic_data_mode"}
              </div>
              <div className="text-emerald-800">Local Guidelines Store: Ready</div>
              <div className="text-slate-700">
                Desktop Integration: {capabilities?.macos_ucg?.available ? "Connected" : "Optional / Portable Mode"}
              </div>
            </div>
          </details>
          <button
            type="button"
            onClick={loadAll}
            className="px-3 py-1.5 rounded-full border border-[#D6CFC2] bg-white hover:bg-[#F4F2EC] font-medium"
          >
            Refresh
          </button>
        </div>
      </div>

      {!isAuthorized && (
        <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900">
          Organiser or Admin role is required to trigger Operations Center runs and decide approvals.
        </div>
      )}

      {capabilities?.schema_compatibility && capabilities.schema_compatibility.revision_compatible_with_0023 === false && (
        <div role="status" data-testid="ops-schema-compat-notice" className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
          <strong>0016 Compatibility Mode:</strong> Read-only overview and event inspection active. Persisted runs require Alembic migration{" "}
          <code>{capabilities.schema_compatibility.required_migration}</code> (missing:{" "}
          {(capabilities.schema_compatibility.missing_columns || []).join(", ")}).
        </div>
      )}

      {errorMsg && (
        <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-red-800">
          {errorMsg}
        </div>
      )}

      {/* A. Operational Assistants Overview */}
      <section data-testid="ops-agent-overview" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-bold uppercase tracking-wider text-[#6B655B]">
            Event Overview · Operational Areas ({metrics.active_agents ?? 3} Active · {metrics.future_ready_agents ?? 2} Planned)
          </h2>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {agents.map((ag: any) => (
            <div
              key={ag.agent_id}
              data-testid={`agent-card-${ag.agent_id}`}
              className={`rounded-2xl border p-4 space-y-2 text-xs ${
                ag.future_ready
                  ? "bg-[#FAF8F4]/70 border-dashed border-[#D6CFC2] opacity-85"
                  : "bg-white border-[#E8E5DC] shadow-2xs"
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="font-bold text-sm text-[#191817]">{ag.agent_name}</div>
                  <div className="text-[11px] text-[#6B655B]">{ag.role}</div>
                </div>
                <span
                  className={`px-2 py-0.5 rounded-full border text-[10px] font-semibold shrink-0 ${
                    ag.future_ready
                      ? "bg-slate-100 text-slate-600 border-slate-300"
                      : "bg-emerald-50 text-emerald-800 border-emerald-200"
                  }`}
                >
                  {ag.future_ready ? "FUTURE READY" : "ACTIVE"}
                </span>
              </div>
              <ul className="space-y-1 text-[11px] text-[#4A463F] list-disc list-inside">
                {(ag.responsibilities || []).map((r: string, i: number) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </section>

      {/* Sub-Navigation */}
      <div className="flex flex-wrap gap-2 border-b border-[#E8E5DC] pb-2 text-xs">
        <button
          type="button"
          onClick={() => setActiveTab("operations")}
          className={`px-3.5 py-1.5 rounded-full font-medium ${
            activeTab === "operations" ? "bg-[#191817] text-white" : "bg-white border border-[#E8E5DC] text-[#4A463F]"
          }`}
        >
          Event Readiness
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("approvals")}
          className={`px-3.5 py-1.5 rounded-full font-medium ${
            activeTab === "approvals" ? "bg-[#191817] text-white" : "bg-white border border-[#E8E5DC] text-[#4A463F]"
          }`}
        >
          Pending Approvals ({pendingApprovals.length})
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("journeys")}
          className={`px-3.5 py-1.5 rounded-full font-medium ${
            activeTab === "journeys" ? "bg-[#191817] text-white" : "bg-white border border-[#E8E5DC] text-[#4A463F]"
          }`}
        >
          Post-Booking Tasks ({journeys.length})
        </button>
      </div>

      {activeTab === "operations" && (
        <div className="space-y-6">
          {/* B. Event Operations Control Bar */}
          <section data-testid="ops-event-controls" className="bg-white border border-[#E8E5DC] rounded-2xl p-4 space-y-3">
            <h2 className="text-sm font-bold text-[#191817]">B. Event Operations Control</h2>
            <div className="flex flex-wrap items-center gap-3">
              <select
                aria-label="Select event for operations"
                value={selectedEventId}
                onChange={(e) => setSelectedEventId(e.target.value)}
                className="flex-1 min-w-[240px] border border-[#D6CFC2] rounded-xl px-3 py-2 text-xs bg-[#FAF8F4]"
              >
                {events.map((ev) => (
                  <option key={ev.id} value={ev.id}>
                    {ev.title} ({ev.city} · {ev.date} · {ev.total_capacity} cap)
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={!selectedEventId || Boolean(busyAction) || isRunActive}
                data-testid="ops-run-readiness-btn"
                onClick={() => handleStartRun("readiness_assessment")}
                className="px-4 py-2 rounded-xl bg-[#191817] hover:bg-[#C85A32] text-white text-xs font-semibold disabled:opacity-40"
              >
                {busyAction === "readiness_assessment" ? "Submitting..." : isRunActive ? "Assessment Active..." : "Start Readiness Assessment"}
              </button>
              <button
                type="button"
                disabled={!selectedEventId || Boolean(busyAction) || isRunActive}
                data-testid="ops-run-curation-btn"
                onClick={() => handleStartRun("performer_curation")}
                className="px-3.5 py-2 rounded-xl border border-[#D6CFC2] bg-white hover:bg-[#F4F2EC] text-xs font-medium disabled:opacity-40"
              >
                {busyAction === "performer_curation" ? "Submitting..." : "Start Performer Curation"}
              </button>
              <button
                type="button"
                disabled={!selectedEventId || Boolean(busyAction) || isRunActive}
                data-testid="ops-run-civic-btn"
                onClick={() => handleStartRun("civic_compliance")}
                className="px-3.5 py-2 rounded-xl border border-[#D6CFC2] bg-white hover:bg-[#F4F2EC] text-xs font-medium disabled:opacity-40"
              >
                {busyAction === "civic_compliance" ? "Submitting..." : "Start Civic Compliance"}
              </button>
            </div>
          </section>

          {loading && !runDetail ? (
            <div className="p-6 text-xs text-[#6B655B]">Loading persisted operations runs...</div>
          ) : runDetail ? (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
              {/* C & D: Execution Graph & Live Timeline */}
              <div className="lg:col-span-6 space-y-4">
                <section data-testid="ops-execution-graph" className="bg-white border border-[#E8E5DC] rounded-2xl p-4 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-sm font-bold text-[#191817]">Task Progress</h3>
                    <div className="flex items-center gap-2">
                      <span
                        data-testid="ops-lifecycle-status"
                        className="px-2.5 py-0.5 rounded-full border text-[10px] font-semibold bg-[#FAF8F4] text-[#191817] border-[#D6CFC2]"
                      >
                        {deriveLifecycleLabel(runDetail.task.status, pollUnavailable)}
                      </span>
                      <span className={`px-2.5 py-0.5 rounded-full border text-[10px] font-semibold ${RUN_STATUS_BADGE[runDetail.task.status] || "bg-slate-100"}`}>
                        {runDetail.task.status}
                      </span>
                    </div>
                  </div>
                  <p className="text-xs text-[#6B655B]">{runDetail.task.plan_summary || runDetail.task.objective}</p>
                  <div className="space-y-2">
                    {(runDetail.steps || []).map((st: any) => (
                      <div key={st.id} className="rounded-xl border border-[#E8E5DC] bg-[#FAF8F4] p-3 text-xs space-y-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-[#191817]">
                            {st.step_order}. {st.title}
                          </span>
                          <span className={`px-2 py-0.5 rounded-full border text-[10px] font-semibold ${RUN_STATUS_BADGE[st.operations_status] || "bg-slate-100"}`}>
                            {st.operations_status}
                          </span>
                        </div>
                        <div className="flex flex-wrap gap-2 text-[10px] text-[#6B655B]">
                          <span className="font-mono">Agent: {st.specialist_agent}</span>
                          {st.execution_duration_ms != null && <span>{st.execution_duration_ms}ms</span>}
                          {Array.isArray(st.depends_on_step_ids) && st.depends_on_step_ids.length > 0 && (
                            <span>Waits on {st.depends_on_step_ids.length} prerequisite(s)</span>
                          )}
                          {st.requires_approval && <span className="text-[#C85A32] font-medium">Approval-gated</span>}
                        </div>
                        {st.decision_summary && <div className="text-[#4A463F]">{st.decision_summary}</div>}
                      </div>
                    ))}
                  </div>
                </section>

                <section data-testid="ops-execution-timeline" className="bg-white border border-[#E8E5DC] rounded-2xl p-4 space-y-3">
                  <h3 className="text-sm font-bold text-[#191817]">Activity History</h3>
                  <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                    {(runDetail.timeline || []).map((ev: any) => (
                      <div key={ev.id} className="text-xs border-l-2 border-[#C85A32] pl-3 py-1">
                        <div className="flex items-center justify-between text-[10px] text-[#6B655B]">
                          <span className="font-mono">{ev.event_type} · {ev.actor_id || ev.actor}</span>
                          <span>{new Date(ev.created_at).toLocaleTimeString()}</span>
                        </div>
                        <div className="text-[#191817] mt-0.5">{ev.message}</div>
                      </div>
                    ))}
                  </div>
                </section>
              </div>

              {/* E: Results & Evidence */}
              <div className="lg:col-span-6 space-y-4">
                <section data-testid="ops-results-evidence" className="bg-white border border-[#E8E5DC] rounded-2xl p-4 space-y-4">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-sm font-bold text-[#191817]">Event Readiness &amp; Supporting Information</h3>
                    {synthStep?.output_payload?.verdict && (
                      <span
                        data-testid="ops-readiness-verdict"
                        className={`px-3 py-1 rounded-full border text-xs font-bold ${
                          VERDICT_BADGE[synthStep.output_payload.verdict] || "bg-slate-100"
                        }`}
                      >
                        {synthStep.output_payload.verdict} · {synthStep.output_payload.readiness_score}/100
                      </span>
                    )}
                  </div>

                  {synthStep?.output_payload?.breakdown && (
                    <div className="grid grid-cols-2 gap-2 text-xs">
                      {Object.entries(synthStep.output_payload.breakdown).map(([k, v]: [string, any]) => (
                        <div key={k} className="rounded-xl bg-[#FAF8F4] border border-[#E8E5DC] p-2.5">
                          <div className="text-[11px] text-[#6B655B] capitalize">{k.replace(/_/g, " ")}</div>
                          <div className="font-bold text-[#191817] mt-0.5">{v.score} / {v.max}</div>
                        </div>
                      ))}
                    </div>
                  )}

                  {opsAssessStep?.output_payload && (
                    <div className="space-y-1.5 border-t border-[#E8E5DC] pt-3 text-xs">
                      <div className="flex items-center justify-between font-bold text-[#191817]">
                        <span>Event Operations Assessment</span>
                        <span className="text-emerald-800">{opsAssessStep.output_payload.operational_readiness_score}/{opsAssessStep.output_payload.max_score}</span>
                      </div>
                      <div className="text-[11px] text-[#4A463F]">{opsAssessStep.output_payload.decision_summary}</div>
                    </div>
                  )}

                  {curationStep?.output_payload && (
                    <div className="space-y-2 border-t border-[#E8E5DC] pt-3 text-xs">
                      <div className="flex items-center justify-between font-bold text-[#191817]">
                        <span>Performer Curation ({curationStep.output_payload.source_type?.replace(/_/g, " ")})</span>
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-[#FAF8F4] border border-[#D6CFC2]">
                          stagematch_used: {String(Boolean(curationStep.output_payload.stagematch_used))}
                        </span>
                      </div>
                      {Array.isArray(curationStep.output_payload.ranked_candidates) && curationStep.output_payload.ranked_candidates.length > 0 && (
                        <div data-testid="ops-candidate-summary" className="grid grid-cols-3 gap-2 text-[10px]">
                          <div className="rounded-lg bg-emerald-50 border border-emerald-200 p-2">
                            <div className="font-semibold text-emerald-900">Ready to Shortlist</div>
                            <div className="text-emerald-800 mt-0.5">
                              {curationStep.output_payload.ranked_candidates.filter((c: any) => !c.has_schedule_conflict && (c.missing_information || []).length === 0).map((c: any) => c.name).join(", ") || "None"}
                            </div>
                          </div>
                          <div className="rounded-lg bg-amber-50 border border-amber-200 p-2">
                            <div className="font-semibold text-amber-900">Needs More Info</div>
                            <div className="text-amber-800 mt-0.5">
                              {curationStep.output_payload.ranked_candidates.filter((c: any) => (c.missing_information || []).length > 0).map((c: any) => c.name).join(", ") || "None"}
                            </div>
                          </div>
                          <div className="rounded-lg bg-red-50 border border-red-200 p-2">
                            <div className="font-semibold text-red-900">Schedule Conflict</div>
                            <div className="text-red-800 mt-0.5">
                              {curationStep.output_payload.ranked_candidates.filter((c: any) => c.has_schedule_conflict).map((c: any) => c.name).join(", ") || "None"}
                            </div>
                          </div>
                        </div>
                      )}
                      {curationStep.output_payload.source_type === "NO_APPLICATIONS_FOUND" && (
                        <div className="rounded-xl bg-amber-50 border border-amber-200 p-2.5 text-[11px] text-amber-900">
                          <strong>NO_APPLICATIONS_FOUND:</strong> {(curationStep.output_payload.missing_information || []).join(" ")}
                        </div>
                      )}
                      {(curationStep.output_payload.ranked_candidates || []).slice(0, 4).map((c: any) => (
                        <div key={c.candidate_id} className="rounded-xl bg-[#FAF8F4] border border-[#E8E5DC] p-2.5 space-y-1">
                          <div className="flex items-center justify-between font-semibold">
                            <span>{c.name}</span>
                            <span className="text-[#C85A32]">{c.match_score}/100</span>
                          </div>
                          <div className="text-[11px] text-[#6B655B]">{(c.reasons || []).join(" ")}</div>
                          {c.has_schedule_conflict && (
                            <div className="text-[10px] text-red-700 font-semibold">Schedule Conflict Detected</div>
                          )}
                          {Array.isArray(c.missing_information) && c.missing_information.length > 0 && (
                            <div className="text-[10px] text-amber-800">Missing: {c.missing_information.join(", ")}</div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}

                  {Array.isArray(synthStep?.output_payload?.findings) && synthStep.output_payload.findings.length > 0 && (
                    <div className="space-y-2 border-t border-[#E8E5DC] pt-3 text-xs">
                      <div className="font-bold text-[#191817]">Structured Readiness Findings</div>
                      {synthStep.output_payload.findings.map((f: any) => (
                        <div key={f.finding_id} className="rounded-xl bg-[#FAF8F4] border border-[#E8E5DC] p-2.5 space-y-1 text-[11px]">
                          <div className="flex items-center justify-between font-semibold">
                            <span className="font-mono text-[#191817]">{f.finding_id} · {f.category}</span>
                            <span className="px-2 py-0.5 rounded-full bg-white border border-[#D6CFC2]">{f.severity}</span>
                          </div>
                          <div className="text-[#4A463F]">{f.explanation}</div>
                        </div>
                      ))}
                    </div>
                  )}

                  {civicStep?.output_payload && (
                    <div className="space-y-2 border-t border-[#E8E5DC] pt-3 text-xs">
                      <div className="flex items-center justify-between">
                        <span className="font-bold text-[#191817]">Compliance Review &amp; Reference Guidelines</span>
                        <span className="px-2 py-0.5 rounded-full bg-amber-50 border border-amber-200 text-amber-900 text-[10px] font-semibold">
                          Risk: {civicStep.output_payload.risk_level}
                        </span>
                      </div>
                      <p className="text-[11px] text-[#6B655B]">{civicStep.output_payload.disclaimer}</p>
                      {(civicStep.output_payload.unknowns || []).length > 0 && (
                        <ul className="text-[11px] text-amber-900 list-disc list-inside bg-amber-50 border border-amber-200 rounded-xl p-2.5">
                          {civicStep.output_payload.unknowns.map((u: string, i: number) => (
                            <li key={i}>{u}</li>
                          ))}
                        </ul>
                      )}
                      {(civicStep.output_payload.rag_evidence || []).slice(0, 4).map((doc: any, idx: number) => (
                        <div key={idx} className="rounded-xl bg-[#FAF8F4] border border-[#E8E5DC] p-2 text-[11px] text-[#4A463F]">
                          <strong className="text-[#191817]">{doc.citation || doc.document_title || doc.title || doc.source_file || `RAG Source ${idx + 1}`}:</strong>{" "}
                          {String(doc.excerpt || doc.content || doc.snippet || "").slice(0, 180)}
                        </div>
                      ))}
                    </div>
                  )}

                  {/* Corrective Actions & Reassessment */}
                  <div data-testid="ops-corrective-actions" className="space-y-3 border-t border-[#E8E5DC] pt-3 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="font-bold text-[#191817]">Recommended Actions</div>
                        <p className="text-[11px] text-[#6B655B]">
                          Actionable next steps identified from the readiness review, with verification and approval controls.
                        </p>
                      </div>
                      <button
                        type="button"
                        data-testid="ops-plan-corrective-btn"
                        disabled={!isAuthorized || Boolean(busyAction) || ACTIVE_TASK_STATUSES.has(runDetail?.task?.status)}
                        onClick={handlePlanCorrectiveActions}
                        className="px-3 py-1.5 rounded-xl bg-[#191817] hover:bg-[#C85A32] text-white text-[11px] font-semibold disabled:opacity-40"
                      >
                        {busyAction === "plan_corrective" ? "Preparing..." : (runDetail?.corrective_actions || []).length > 0 ? "Actions Prepared" : "Prepare Recommended Actions"}
                      </button>
                    </div>

                    {(runDetail?.corrective_actions || []).length === 0 ? (
                      <div className="rounded-xl bg-[#FAF8F4] border border-[#E8E5DC] p-3 text-[11px] text-[#6B655B]">
                        Click <strong>Prepare Recommended Actions</strong> to review next steps for this event.
                      </div>
                    ) : (
                      <div className="space-y-2">
                        {(runDetail.corrective_actions || []).map((ca: any) => {
                          const isExpanded = expandedActionId === ca.action_id;
                          const isCompleted = ca.status === "COMPLETED";
                          const isGated = Boolean(ca.requires_approval);
                          const statusBadgeClass =
                            ca.status === "COMPLETED"
                              ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                              : ca.status === "AWAITING_APPROVAL" || ca.status === "BLOCKED"
                                ? "bg-amber-50 border-amber-200 text-amber-900"
                                : ca.status === "FAILED" || ca.status === "VERIFICATION_FAILED"
                                  ? "bg-red-50 border-red-200 text-red-800"
                                  : "bg-slate-100 border-slate-200 text-slate-800";

                          return (
                            <div
                              key={ca.action_id}
                              data-testid={`ops-ca-card-${ca.required_operation}`}
                              className="rounded-xl border border-[#E8E5DC] bg-[#FAF8F4] p-3 space-y-2 text-[11px]"
                            >
                              <div className="flex flex-wrap items-start justify-between gap-2">
                                <div className="space-y-0.5">
                                  <div className="font-semibold text-[#191817]">{ca.description}</div>
                                  <div className="text-[#6B655B]">
                                    Finding: <span className="font-mono text-[#191817]">{ca.source_finding_id}</span> · Specialist:{" "}
                                    <span className="font-mono text-[#191817]">{ca.responsible_agent}</span> · Risk:{" "}
                                    <span className="font-semibold">{ca.risk_classification}</span> ·{" "}
                                    <span>{isGated ? "Approval Required" : "Auto-Executable"}</span>
                                  </div>
                                  {ca.business_reason && (
                                    <div className="text-[#4A463F]">{ca.business_reason}</div>
                                  )}
                                </div>
                                <div className="flex items-center gap-1.5">
                                  <span
                                    data-testid={`ops-ca-status-${ca.required_operation}`}
                                    className={`px-2 py-0.5 rounded-full border font-semibold ${statusBadgeClass}`}
                                  >
                                    {ca.status}
                                  </span>
                                  <button
                                    type="button"
                                    onClick={() => setExpandedActionId(isExpanded ? null : ca.action_id)}
                                    className="px-2 py-0.5 rounded-lg border border-[#D6CFC2] bg-white hover:bg-[#F4F2EC] font-medium"
                                  >
                                    {isExpanded ? "Hide Details" : "Details"}
                                  </button>
                                  {!isGated && !isCompleted && (
                                    <button
                                      type="button"
                                      data-testid={`ops-exec-action-${ca.required_operation}`}
                                      disabled={!isAuthorized || Boolean(busyAction)}
                                      onClick={() => handleExecuteCorrectiveAction(ca.action_id)}
                                      className="px-2.5 py-0.5 rounded-lg bg-[#191817] hover:bg-[#2D6638] text-white font-semibold disabled:opacity-40"
                                    >
                                      {busyAction === `exec_${ca.action_id}` ? "Executing..." : "Execute Action"}
                                    </button>
                                  )}
                                </div>
                              </div>

                              {ca.verification_result && (
                                <div
                                  data-testid={`ops-ca-verify-${ca.required_operation}`}
                                  className={`rounded-lg border p-2 ${
                                    ca.verification_result.verified
                                      ? "bg-emerald-50 border-emerald-200 text-emerald-900"
                                      : "bg-red-50 border-red-200 text-red-900"
                                  }`}
                                >
                                  <strong>Verification:</strong>{" "}
                                  {ca.verification_result.postcondition || ca.verification_result.reason}
                                </div>
                              )}

                              {isExpanded && (
                                <div className="rounded-lg border border-[#E8E5DC] bg-white p-2.5 space-y-1.5 font-mono text-[10px] text-[#4A463F]">
                                  <div><strong>Action ID:</strong> {ca.action_id} · <strong>Operation:</strong> {ca.required_operation}</div>
                                  {ca.audit_reference && <div><strong>Audit Ref:</strong> {ca.audit_reference}</div>}
                                  {ca.before_state && (
                                    <div><strong>Before:</strong> {JSON.stringify(ca.before_state)}</div>
                                  )}
                                  {ca.after_state && (
                                    <div><strong>After:</strong> {JSON.stringify(ca.after_state)}</div>
                                  )}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {runDetail?.reassessment && (
                      <div
                        data-testid="ops-readiness-reassessment"
                        className="rounded-xl border border-[#D6CFC2] bg-white p-3 space-y-1.5 text-[11px]"
                      >
                        <div className="flex items-center justify-between font-bold text-[#191817]">
                          <span>Updated Readiness Reassessment</span>
                          <span>
                            {runDetail.reassessment.verdict} · {runDetail.reassessment.readiness_score}/100
                          </span>
                        </div>
                        <p className="text-[#4A463F]">{runDetail.reassessment.explanation}</p>
                        {Array.isArray(runDetail.reassessment.unresolved_warnings) &&
                          runDetail.reassessment.unresolved_warnings.length > 0 && (
                            <ul className="list-disc list-inside text-amber-900 bg-amber-50 border border-amber-200 rounded-lg p-2 space-y-0.5">
                              {runDetail.reassessment.unresolved_warnings.map((w: string, i: number) => (
                                <li key={i}>{w}</li>
                              ))}
                            </ul>
                          )}
                      </div>
                    )}
                  </div>
                </section>
              </div>
            </div>
          ) : (
            <div className="bg-white border border-[#E8E5DC] rounded-2xl p-6 text-xs text-[#6B655B]">
              Select an event above and click <strong>Start Readiness Assessment</strong> to execute the autonomous multi-agent workflow.
            </div>
          )}
        </div>
      )}

      {/* F. Approval Center */}
      {activeTab === "approvals" && (
        <section data-testid="ops-approval-center" className="bg-white border border-[#E8E5DC] rounded-2xl p-4 space-y-3">
          <h2 className="text-sm font-bold text-[#191817]">F. Organiser Approval Center</h2>
          {pendingApprovals.length === 0 ? (
            <p className="text-xs text-[#6B655B]">No pending consequential approvals.</p>
          ) : (
            <div className="space-y-2">
              {pendingApprovals.map((ap: any) => (
                <div key={ap.id} className="rounded-xl border border-[#E8E5DC] bg-[#FAF8F4] p-3 flex flex-wrap items-center justify-between gap-3 text-xs">
                  <div>
                    <div className="font-semibold text-[#191817]">{ap.title}</div>
                    <div className="text-[#6B655B] mt-0.5">{ap.reason || ap.summary}</div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={Boolean(busyAction)}
                      onClick={() => handleDecision(ap.id, true)}
                      className="px-3 py-1.5 rounded-lg bg-[#191817] hover:bg-[#2D6638] text-white font-semibold disabled:opacity-40"
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      disabled={Boolean(busyAction)}
                      onClick={() => handleDecision(ap.id, false)}
                      className="px-3 py-1.5 rounded-lg border border-red-200 text-red-700 hover:bg-red-50 font-medium disabled:opacity-40"
                    >
                      Reject
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {/* G. Booking-to-Journey Integration */}
      {activeTab === "journeys" && (
        <section data-testid="ops-journeys-view" className="bg-white border border-[#E8E5DC] rounded-2xl p-4 space-y-3">
          <h2 className="text-sm font-bold text-[#191817]">Booking-to-Journey DAG Executions</h2>
          {journeys.length === 0 ? (
            <p className="text-xs text-[#6B655B]">No persisted post-booking journeys found for this account yet.</p>
          ) : (
            <div className="space-y-3">
              {journeys.map((jWrap: any) => (
                <div key={jWrap.journey.id} className="rounded-xl border border-[#E8E5DC] bg-[#FAF8F4] p-3 space-y-2 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-bold text-[#191817]">
                      {jWrap.journey.event_title} ({jWrap.journey.booking_code})
                    </span>
                    <span className="px-2 py-0.5 rounded-full border border-[#D6CFC2] bg-white text-[10px] font-semibold">
                      {jWrap.journey.status}
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {(jWrap.actions || []).map((act: any) => (
                      <span
                        key={act.id}
                        className="px-2 py-0.5 rounded-lg bg-white border border-[#E8E5DC] text-[10px]"
                      >
                        {act.target_app}: <strong>{act.status === "COMPLETED" ? "COMPLETED" : act.status === "REQUIRES_PERMISSION" ? "AWAITING_PERMISSION" : act.status}</strong>
                      </span>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
