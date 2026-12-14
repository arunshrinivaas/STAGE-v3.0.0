"use client";

import React, { useCallback, useEffect, useState } from "react";
import { api } from "@/services/api";
import { initiateGmailOAuth } from "@/lib/gmailOAuth";
import {
  AgenticApproval,
  AgenticPolicy,
  AgenticTask,
  AgenticTaskDetail,
  CivicPermissionCase,
  CommsWorkspaceResponse,
  SchedulingWorkspaceResponse,
} from "@/types";
import {
  SparklesIcon,
  CheckCircleIcon,
  ShieldCheckIcon,
  ClockIcon,
} from "@/components/ui/Icons";

const SCENARIO_PRESETS = [
  {
    title: "Full Event Lifecycle (500 Attendees, Chennai)",
    objective:
      "Organise a charity music event in Chennai for 500 attendees next month. Find a suitable venue and performer, coordinate permissions, prepare the event budget and revenue allocation, schedule the milestones, and coordinate the required communications.",
    instructions:
      "Do not contact anyone or submit any application without my approval.",
  },
  {
    title: "Chennai Concert Dec 20 (Calendar + Reminders)",
    objective:
      "Organise a fundraising concert in Chennai for December 20. Create a preparation schedule. Remind me 15 days before about civic permissions, 10 days before about performer confirmation, 7 days before about ticketing readiness, and 3 days before about venue inspection. Add these to my Apple Calendar and Reminders.",
    instructions:
      "Do not contact anyone or submit any application without my approval.",
  },
  {
    title: "Chennai Child-Welfare Fundraising Event",
    objective:
      "Plan a fundraising event in Chennai for a verified child welfare cause. Find suitable performers and venues, research civic permissions, create a preparation checklist, identify important deadlines and prepare reminders.",
    instructions:
      "Do not contact anyone or submit any application without my approval.",
  },
  {
    title: "Venue & Civic Compliance Audit",
    objective:
      "Find suitable acoustic venues in Chennai, check sound curfew guidelines, and schedule preparation reminders.",
    instructions: "Do not submit any municipal application without my approval.",
  },
];

const STATUS_BADGE: Record<string, string> = {
  SUBMITTED: "bg-neutral-100 text-neutral-700 border-neutral-300",
  PLANNING: "bg-amber-50 text-amber-800 border-amber-200",
  READY: "bg-blue-50 text-blue-800 border-blue-200",
  RUNNING: "bg-indigo-50 text-indigo-800 border-indigo-200",
  AWAITING_APPROVAL: "bg-[#C85A32]/10 text-[#C85A32] border-[#C85A32]/30",
  VERIFYING: "bg-purple-50 text-purple-800 border-purple-200",
  COMPLETED: "bg-[#2D6638]/10 text-[#2D6638] border-[#2D6638]/30",
  PAUSED: "bg-amber-50 text-amber-800 border-amber-300",
  FAILED: "bg-red-50 text-red-700 border-red-200",
  CANCELLED: "bg-neutral-100 text-neutral-500 border-neutral-200",
  SKIPPED: "bg-neutral-100 text-neutral-600 border-neutral-200",
};

export default function AiCommandCentrePage() {
  const [objective, setObjective] = useState(SCENARIO_PRESETS[0].objective);
  const [instructions, setInstructions] = useState(SCENARIO_PRESETS[0].instructions);
  const [tasks, setTasks] = useState<AgenticTask[]>([]);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);
  const [detail, setDetail] = useState<AgenticTaskDetail | null>(null);
  const [approvals, setApprovals] = useState<AgenticApproval[]>([]);
  const [policies, setPolicies] = useState<AgenticPolicy[]>([]);
  const [scheduling, setScheduling] = useState<SchedulingWorkspaceResponse | null>(null);
  const [comms, setComms] = useState<CommsWorkspaceResponse | null>(null);
  const [civicCases, setCivicCases] = useState<CivicPermissionCase[]>([]);
  const [delegations, setDelegations] = useState<Array<{
    id: string;
    granting_user_id: string;
    requesting_user_id: string;
    target_user_id: string;
    allowed_tools: string[];
    status: string;
    expires_at?: string;
  }>>([]);
  const [statusFilter, setStatusFilter] = useState<string>("ALL");
  const [activeTab, setActiveTab] = useState<"workspace" | "schedules" | "comms" | "civic" | "approvals" | "policies" | "delegations">("workspace");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [needsV3Auth, setNeedsV3Auth] = useState(false);
  const [v3Email, setV3Email] = useState("");
  const [v3Password, setV3Password] = useState("");
  const [draftRecipientType, setDraftRecipientType] = useState("venue");
  const [draftRecipientName, setDraftRecipientName] = useState("");
  const [draftRecipientEmail, setDraftRecipientEmail] = useState("");
  const [draftSubject, setDraftSubject] = useState("");
  const [draftBody, setDraftBody] = useState("");
  const [draftAttachments, setDraftAttachments] = useState<
    Array<{ filename: string; mime_type: string; size_bytes: number; content_base64: string }>
  >([]);
  const [draftError, setDraftError] = useState<string | null>(null);
  const [draftSaving, setDraftSaving] = useState(false);

  const formatBytes = (bytes: number) => {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  };

  const handleDraftFilesSelected = async (e: React.ChangeEvent<HTMLInputElement>) => {
    setDraftError(null);
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (files.length === 0) return;
    try {
      const next = [...draftAttachments];
      for (const file of files) {
        if (file.size === 0) {
          throw new Error(`Attachment '${file.name}' is empty.`);
        }
        if (file.size > 10 * 1024 * 1024) {
          throw new Error(`Attachment '${file.name}' exceeds the 10 MB per-file limit.`);
        }
        const b64 = await new Promise<string>((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => {
            const res = String(reader.result || "");
            const idx = res.indexOf(",");
            resolve(idx >= 0 ? res.slice(idx + 1) : res);
          };
          reader.onerror = () => reject(new Error(`Failed to read '${file.name}'.`));
          reader.readAsDataURL(file);
        });
        next.push({
          filename: file.name,
          mime_type: file.type || "application/octet-stream",
          size_bytes: file.size,
          content_base64: b64,
        });
      }
      const totalBytes = next.reduce((acc, item) => acc + item.size_bytes, 0);
      if (totalBytes > 20 * 1024 * 1024) {
        throw new Error("Total attachment size exceeds the 20 MB per-message limit.");
      }
      setDraftAttachments(next);
    } catch (err: unknown) {
      setDraftError(err instanceof Error ? err.message : "Invalid attachment selected.");
    }
  };

  const handleCreateCommsDraft = async (e: React.FormEvent) => {
    e.preventDefault();
    setDraftError(null);
    setDraftSaving(true);
    try {
      await api.createAgenticCommsDraft({
        recipientType: draftRecipientType,
        recipientName: draftRecipientName.trim(),
        recipientEmail: draftRecipientEmail.trim() || undefined,
        subject: draftSubject.trim(),
        bodyText: draftBody.trim(),
        taskId: selectedTaskId || undefined,
        attachments: draftAttachments.map((a) => ({
          filename: a.filename,
          mime_type: a.mime_type !== "application/octet-stream" ? a.mime_type : undefined,
          content_base64: a.content_base64,
        })),
      });
      setDraftRecipientName("");
      setDraftRecipientEmail("");
      setDraftSubject("");
      setDraftBody("");
      setDraftAttachments([]);
      await loadWorkspaceData();
    } catch (err: unknown) {
      setDraftError(err instanceof Error ? err.message : "Failed to prepare correspondence draft.");
    } finally {
      setDraftSaving(false);
    }
  };

  const loadWorkspaceData = useCallback(async () => {
    try {
      const [taskList, approvalList, policyList, schedRes, commsRes, civicRes, delegationRes] = await Promise.all([
        api.listAgenticTasks(statusFilter === "ALL" ? undefined : statusFilter),
        api.listAgenticApprovals("PENDING"),
        api.listAgenticPolicies(),
        api.listAgenticSchedules(),
        api.listAgenticComms(),
        api.listCivicCases(),
        api.listAgenticDelegations().catch(() => []),
      ]);
      setTasks(taskList);
      setApprovals(approvalList);
      setPolicies(policyList);
      setScheduling(schedRes);
      setComms(commsRes);
      setCivicCases(civicRes);
      setDelegations(delegationRes);
      setNeedsV3Auth(false);
      setError(null);
      if (selectedTaskId) {
        const d = await api.getAgenticTask(selectedTaskId);
        setDetail(d);
      } else if (taskList.length > 0) {
        setSelectedTaskId(taskList[0].id);
        const d = await api.getAgenticTask(taskList[0].id);
        setDetail(d);
      }
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Failed to load Agentic Workspace.";
      const status = (err as { status?: number })?.status;
      if (status === 401 || msg.includes("401")) {
        setNeedsV3Auth(true);
      }
      setError(msg);
    }
  }, [selectedTaskId, statusFilter]);

  useEffect(() => {
    loadWorkspaceData();
  }, [loadWorkspaceData]);

  useEffect(() => {
    const activeStatuses = new Set(["SUBMITTED", "PLANNING", "READY", "RUNNING", "VERIFYING"]);
    const isTaskActive =
      (detail?.task && activeStatuses.has(detail.task.status)) ||
      tasks.some((t) => activeStatuses.has(t.status));
    if (!isTaskActive) return;
    const timer = setInterval(() => {
      void loadWorkspaceData();
    }, 2000);
    return () => clearInterval(timer);
  }, [detail, tasks, loadWorkspaceData]);

  const handleSubmitObjective = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!objective.trim()) return;
    setIsSubmitting(true);
    setError(null);
    try {
      const created = await api.createAgenticTask({
        objective: objective.trim(),
        instructions: instructions.trim() || undefined,
        runAsync: false,
      });
      setSelectedTaskId(created.task.id);
      setDetail(created);
      await loadWorkspaceData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to create agentic task.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleV3Reauth = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setActionBusy("v3-login");
    try {
      const res = await api.v3Login({ email: v3Email.trim(), password: v3Password });
      localStorage.setItem("stage_v3_auth_token", res.token);
      localStorage.setItem("stage_auth_token", res.token);
      localStorage.setItem("stage_current_user", JSON.stringify(res.user));
      setNeedsV3Auth(false);
      setV3Password("");
      await loadWorkspaceData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to sign in to STAGE v3.");
    } finally {
      setActionBusy(null);
    }
  };

  const handleApprovalDecision = async (approvalId: string, approved: boolean) => {
    setError(null);
    setActionBusy(approvalId);
    try {
      await api.decideAgenticApproval(
        approvalId,
        approved,
        approved ? "Approved in Agentic Workspace." : "Rejected in Agentic Workspace."
      );
      await loadWorkspaceData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to record approval decision.");
    } finally {
      setActionBusy(null);
    }
  };

  const handleTaskControl = async (taskId: string, action: "pause" | "resume" | "cancel") => {
    setError(null);
    setActionBusy(`${taskId}:${action}`);
    try {
      if (action === "pause") await api.pauseAgenticTask(taskId);
      if (action === "resume") await api.resumeAgenticTask(taskId);
      if (action === "cancel") await api.cancelAgenticTask(taskId);
      await loadWorkspaceData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : `Failed to ${action} task.`);
    } finally {
      setActionBusy(null);
    }
  };

  const handleTogglePolicy = async (policy: AgenticPolicy) => {
    setError(null);
    try {
      await api.updateAgenticPolicy(policy.id, { enabled: !policy.enabled });
      await loadWorkspaceData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to update policy.");
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4 border-b border-black/10 pb-4">
        <div>
          <div className="flex items-center gap-2 text-xs uppercase tracking-widest text-[#C85A32] font-semibold">
            <SparklesIcon className="w-4 h-4" />
            STAGE Agentic Operating Core
          </div>
          <h1 className="text-2xl font-serif text-[#191817] mt-1">
            Autonomous Multi-Agent Workspace
          </h1>
          <p className="text-sm text-neutral-600">
            Delegate planning, discovery, civic compliance, and reminders to ADK specialists under server-enforced policies.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          {(["workspace", "schedules", "comms", "civic", "approvals", "policies", "delegations"] as const).map((tab) => (
            <button
              key={tab}
              onClick={() => setActiveTab(tab)}
              className={`px-3 py-1.5 text-xs font-medium rounded-lg border transition ${
                activeTab === tab
                  ? "bg-[#191817] text-white border-[#191817]"
                  : "bg-white text-[#191817] border-black/15 hover:bg-neutral-50"
              }`}
            >
              {tab === "workspace" && "Orchestrator & Plan"}
              {tab === "schedules" && `Schedule & Sync (${scheduling?.schedules.length ?? 0})`}
              {tab === "comms" && `Communications (${comms?.messages.length ?? 0})`}
              {tab === "civic" && `Civic Permissions (${civicCases.length})`}
              {tab === "approvals" && `Approval Centre (${approvals.length})`}
              {tab === "policies" && `Autonomy Policies (${policies.length})`}
              {tab === "delegations" && `Delegations (${delegations.length})`}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-lg border border-red-200 bg-red-50 text-xs text-red-700">
          {error}
        </div>
      )}

      {needsV3Auth && (
        <form
          onSubmit={handleV3Reauth}
          className="bg-amber-50 border border-amber-200 rounded-xl p-4 flex flex-col md:flex-row md:items-end gap-3"
        >
          <div className="flex-1 space-y-1">
            <div className="text-xs font-semibold text-amber-900">
              STAGE v3 Session Required
            </div>
            <p className="text-[11px] text-amber-800">
              Sign in with your PostgreSQL v3 organiser credentials to load live agentic tasks and approvals.
            </p>
          </div>
          <input
            type="email"
            required
            value={v3Email}
            onChange={(e) => setV3Email(e.target.value)}
            placeholder="Email"
            className="rounded-lg border border-amber-300 bg-white px-2.5 py-1.5 text-xs"
          />
          <input
            type="password"
            required
            value={v3Password}
            onChange={(e) => setV3Password(e.target.value)}
            placeholder="Password"
            className="rounded-lg border border-amber-300 bg-white px-2.5 py-1.5 text-xs"
          />
          <button
            type="submit"
            disabled={actionBusy === "v3-login"}
            className="px-3 py-1.5 rounded-lg bg-[#191817] text-white text-xs font-medium disabled:opacity-50"
          >
            {actionBusy === "v3-login" ? "Signing in..." : "Sign in v3"}
          </button>
        </form>
      )}

      {/* 1. Objective Input */}
      <form
        onSubmit={handleSubmitObjective}
        className="bg-white border border-black/10 rounded-xl p-5 space-y-3 shadow-sm"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="text-xs font-semibold uppercase tracking-wider text-neutral-600">
            Objective & Operating Instructions
          </label>
          <div className="flex gap-2">
            {SCENARIO_PRESETS.map((preset) => (
              <button
                type="button"
                key={preset.title}
                onClick={() => {
                  setObjective(preset.objective);
                  setInstructions(preset.instructions);
                }}
                className="text-xs px-2.5 py-1 rounded-md border border-black/10 bg-[#FAF8F4] hover:bg-neutral-100 text-[#191817]"
              >
                Load: {preset.title}
              </button>
            ))}
          </div>
        </div>
        <textarea
          value={objective}
          onChange={(e) => setObjective(e.target.value)}
          rows={3}
          placeholder="Describe your event or social-impact objective..."
          className="w-full rounded-lg border border-black/15 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-[#C85A32]/30"
        />
        <input
          type="text"
          value={instructions}
          onChange={(e) => setInstructions(e.target.value)}
          placeholder="Constraints / instructions (e.g., Do not contact anyone without my approval)"
          className="w-full rounded-lg border border-black/15 px-3 py-2 text-xs text-neutral-700 focus:outline-none focus:ring-2 focus:ring-[#C85A32]/30"
        />
        <div className="flex justify-end">
          <button
            type="submit"
            disabled={isSubmitting}
            className="px-4 py-2 rounded-lg bg-[#191817] text-white text-xs font-semibold hover:bg-black/85 disabled:opacity-50"
          >
            {isSubmitting ? "Planning & Delegating..." : "Launch Agentic Task"}
          </button>
        </div>
      </form>

      {activeTab === "approvals" && (
        <div className="bg-white border border-black/10 rounded-xl p-5 space-y-3">
          <h2 className="text-base font-semibold text-[#191817] flex items-center gap-2">
            <ShieldCheckIcon className="w-4 h-4 text-[#C85A32]" />
            Approval Centre
          </h2>
          {approvals.length === 0 ? (
            <p className="text-xs text-neutral-500">No pending approval requests.</p>
          ) : (
            <div className="space-y-3">
              {approvals.map((app) => (
                <div key={app.id} className="p-4 rounded-lg border border-[#C85A32]/30 bg-[#FAF8F4] space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-[#191817]">{app.title}</span>
                    <span className="text-[11px] px-2 py-0.5 rounded border bg-white text-[#C85A32] border-[#C85A32]/30">
                      {app.specialist_agent} · {app.action_category}
                    </span>
                  </div>
                  <p className="text-xs text-neutral-700">
                    <strong>Reason:</strong> {app.reason}
                  </p>
                  <p className="text-xs text-neutral-600">
                    <strong>Consequence:</strong> {app.consequence}
                  </p>
                  {Array.isArray(app.proposed_payload?.attachments) &&
                    app.proposed_payload.attachments.length > 0 && (
                      <div className="p-2.5 rounded bg-white border border-black/10 space-y-1">
                        <div className="text-[11px] font-semibold text-[#191817]">
                          Included Attachments ({app.proposed_payload.attachments.length}):
                        </div>
                        <ul className="space-y-0.5 text-[11px] text-neutral-700">
                          {app.proposed_payload.attachments.map(
                            (
                              att: { filename?: string; mime_type?: string; size_bytes?: number },
                              idx: number
                            ) => (
                              <li key={idx}>
                                {att.filename || "attachment"} · {att.mime_type || "unknown"} ·{" "}
                                {formatBytes(Number(att.size_bytes || 0))}
                              </li>
                            )
                          )}
                        </ul>
                      </div>
                    )}
                  <div className="flex gap-2 pt-1">
                    <button
                      onClick={() => handleApprovalDecision(app.id, true)}
                      className="px-3 py-1.5 text-xs font-medium rounded-md bg-[#2D6638] text-white hover:opacity-90"
                    >
                      Approve & Continue
                    </button>
                    <button
                      onClick={() => handleApprovalDecision(app.id, false)}
                      className="px-3 py-1.5 text-xs font-medium rounded-md border border-black/15 bg-white text-neutral-700 hover:bg-neutral-50"
                    >
                      Reject (Skip External Action)
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {activeTab === "policies" && (
        <div className="bg-white border border-black/10 rounded-xl p-5 space-y-3">
          <h2 className="text-base font-semibold text-[#191817]">Autonomy Settings & Policy Rules</h2>
          <div className="divide-y divide-black/10">
            {policies.map((pol) => (
              <div key={pol.id} className="py-3 flex items-center justify-between gap-4">
                <div>
                  <div className="text-sm font-medium text-[#191817]">{pol.name}</div>
                  <div className="text-xs text-neutral-600">{pol.description}</div>
                  <div className="text-[11px] text-neutral-500 mt-0.5">
                    Category: <code>{pol.action_category}</code> · Level:{" "}
                    <strong>{pol.autonomy_level}</strong>
                  </div>
                </div>
                <button
                  onClick={() => handleTogglePolicy(pol)}
                  className={`px-3 py-1 rounded-md text-xs font-medium border ${
                    pol.enabled
                      ? "bg-[#2D6638]/10 text-[#2D6638] border-[#2D6638]/30"
                      : "bg-neutral-100 text-neutral-500 border-neutral-300"
                  }`}
                >
                  {pol.enabled ? "Enabled" : "Disabled"}
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {activeTab === "delegations" && (
        <div className="bg-white border border-black/10 rounded-xl p-5 space-y-3">
          <h2 className="text-base font-semibold text-[#191817]">Cross-Principal Delegations</h2>
          {delegations.length === 0 ? (
            <p className="text-xs text-neutral-500">No active or pending principal delegations.</p>
          ) : (
            <div className="divide-y divide-black/10">
              {delegations.map((del) => (
                <div key={del.id} className="py-3 flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-xs font-semibold text-[#191817]">
                      {del.requesting_user_id} → {del.target_user_id} ({del.status})
                    </div>
                    <div className="text-[11px] text-neutral-500">
                      Tools: {(del.allowed_tools || []).join(", ") || "None"}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    {del.status === "PENDING" && (
                      <button
                        disabled={actionBusy === del.id}
                        onClick={async () => {
                          setActionBusy(del.id);
                          try {
                            await api.approveAgenticDelegation(del.id);
                            await loadWorkspaceData();
                          } catch (err: any) {
                            setError(err?.message || "Failed to approve delegation.");
                          } finally {
                            setActionBusy(null);
                          }
                        }}
                        className="px-3 py-1 rounded-md text-xs font-medium bg-[#2D6638] text-white disabled:opacity-50"
                      >
                        Approve
                      </button>
                    )}
                    {del.status !== "REVOKED" && (
                      <button
                        disabled={actionBusy === del.id}
                        onClick={async () => {
                          setActionBusy(del.id);
                          try {
                            await api.revokeAgenticDelegation(del.id);
                            await loadWorkspaceData();
                          } catch (err: any) {
                            setError(err?.message || "Failed to revoke delegation.");
                          } finally {
                            setActionBusy(null);
                          }
                        }}
                        className="px-3 py-1 rounded-md text-xs font-medium border border-red-300 text-red-700 disabled:opacity-50"
                      >
                        Revoke
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {activeTab === "workspace" && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* 5. Task Monitoring */}
          <div className="bg-white border border-black/10 rounded-xl p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#191817] flex items-center gap-1.5">
                <ClockIcon className="w-4 h-4 text-neutral-600" />
                Task Monitor
              </h2>
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="text-xs border border-black/15 rounded-md px-2 py-1 bg-white"
              >
                <option value="ALL">All</option>
                <option value="AWAITING_APPROVAL">Awaiting Approval</option>
                <option value="RUNNING">Running</option>
                <option value="COMPLETED">Completed</option>
                <option value="PAUSED">Paused</option>
                <option value="FAILED">Failed</option>
                <option value="CANCELLED">Cancelled</option>
              </select>
            </div>
            <div className="space-y-2 max-h-[520px] overflow-y-auto">
              {tasks.length === 0 ? (
                <p className="text-xs text-neutral-500">No tasks yet. Submit an objective above.</p>
              ) : (
                tasks.map((t) => (
                  <button
                    key={t.id}
                    onClick={() => setSelectedTaskId(t.id)}
                    className={`w-full text-left p-3 rounded-lg border transition ${
                      selectedTaskId === t.id
                        ? "border-[#191817] bg-[#FAF8F4]"
                        : "border-black/10 hover:bg-neutral-50"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-[#191817] truncate">
                        {t.title}
                      </span>
                      <span
                        className={`text-[10px] px-1.5 py-0.5 rounded border ${
                          STATUS_BADGE[t.status] || STATUS_BADGE.SUBMITTED
                        }`}
                      >
                        {t.status}
                      </span>
                    </div>
                    <p className="text-[11px] text-neutral-500 mt-1 line-clamp-2">
                      {t.plan_summary || t.objective}
                    </p>
                  </button>
                ))
              )}
            </div>
          </div>

          {/* 2, 3, 4, 6: Execution Plan, Agent Activity, Inline Approvals & Audit History */}
          <div className="lg:col-span-2 space-y-4">
            {detail ? (
              <>
                <div className="bg-white border border-black/10 rounded-xl p-5 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <span
                        className={`text-[11px] px-2 py-0.5 rounded border ${
                          STATUS_BADGE[detail.task.status] || STATUS_BADGE.SUBMITTED
                        }`}
                      >
                        {detail.task.status}
                      </span>
                      <h3 className="text-base font-semibold text-[#191817] mt-1">
                        {detail.task.title}
                      </h3>
                      <p className="text-xs text-neutral-600">{detail.task.plan_summary}</p>
                    </div>
                    <div className="flex gap-2">
                      {detail.task.status === "PAUSED" ? (
                        <button
                          onClick={() => handleTaskControl(detail.task.id, "resume")}
                          className="px-2.5 py-1 text-xs rounded border border-black/15 bg-white hover:bg-neutral-50"
                        >
                          Resume
                        </button>
                      ) : (
                        !["COMPLETED", "CANCELLED"].includes(detail.task.status) && (
                          <button
                            onClick={() => handleTaskControl(detail.task.id, "pause")}
                            className="px-2.5 py-1 text-xs rounded border border-black/15 bg-white hover:bg-neutral-50"
                          >
                            Pause
                          </button>
                        )
                      )}
                      {!["COMPLETED", "CANCELLED"].includes(detail.task.status) && (
                        <button
                          onClick={() => handleTaskControl(detail.task.id, "cancel")}
                          className="px-2.5 py-1 text-xs rounded border border-red-200 text-red-700 bg-red-50 hover:bg-red-100"
                        >
                          Cancel
                        </button>
                      )}
                    </div>
                  </div>

                  {detail.approvals
                    .filter((a) => a.status === "PENDING")
                    .map((app) => (
                      <div
                        key={app.id}
                        className="p-3 rounded-lg border border-[#C85A32]/30 bg-[#FAF8F4] flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3"
                      >
                        <div>
                          <div className="text-xs font-semibold text-[#C85A32]">
                            Approval Required: {app.title}
                          </div>
                          <div className="text-xs text-neutral-700">{app.reason}</div>
                        </div>
                        <div className="flex gap-2 shrink-0">
                          <button
                            onClick={() => handleApprovalDecision(app.id, true)}
                            className="px-2.5 py-1 text-xs rounded bg-[#2D6638] text-white"
                          >
                            Approve
                          </button>
                          <button
                            onClick={() => handleApprovalDecision(app.id, false)}
                            className="px-2.5 py-1 text-xs rounded border border-black/15 bg-white"
                          >
                            Reject
                          </button>
                        </div>
                      </div>
                    ))}

                  {/* Unified Event Lifecycle Readiness Overview (from live PostgreSQL state) */}
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 pt-2 border-t border-black/10">
                    <div className="p-2.5 rounded-lg bg-[#FAF8F4] border border-black/10">
                      <div className="text-[10px] uppercase text-neutral-500">Steps Completed</div>
                      <div className="text-sm font-semibold text-[#191817]">
                        {detail.steps.filter((s) => s.status === "COMPLETED").length} / {detail.steps.length}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-[#FAF8F4] border border-black/10">
                      <div className="text-[10px] uppercase text-neutral-500">Civic Case</div>
                      <div className="text-xs font-semibold text-[#191817]">
                        {civicCases.find((c) => c.task_id === detail.task.id)?.status || "Not assessed"}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-[#FAF8F4] border border-black/10">
                      <div className="text-[10px] uppercase text-neutral-500">Financial Preview</div>
                      <div className="text-xs font-semibold text-[#191817]">
                        {(() => {
                          const fin = detail.steps.find((s) => s.tool_name === "pg_evaluate_causes_and_allocation")?.output_payload;
                          const gross = fin?.model_1_allocation_sample?.gross_amount;
                          return gross ? `Model 1: ₹${gross}` : "Pending";
                        })()}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-lg bg-[#FAF8F4] border border-black/10">
                      <div className="text-[10px] uppercase text-neutral-500">Comms / Milestones</div>
                      <div className="text-xs font-semibold text-[#191817]">
                        {(comms?.messages.filter((m) => m.task_id === detail.task.id).length ?? 0)} msg ·{" "}
                        {(scheduling?.schedules.find((s) => s.schedule.task_id === detail.task.id)?.items.length ?? 0)} items
                      </div>
                    </div>
                  </div>
                </div>

                {/* Execution Plan & Specialist Agent Activity */}
                <div className="bg-white border border-black/10 rounded-xl p-5 space-y-3">
                  <h4 className="text-sm font-semibold text-[#191817] flex items-center gap-1.5">
                    <CheckCircleIcon className="w-4 h-4 text-[#2D6638]" />
                    Execution Plan & Specialist Activity
                  </h4>
                  <div className="space-y-2">
                    {detail.steps.map((st) => (
                      <div key={st.id} className="p-3 rounded-lg border border-black/10 bg-[#FAF8F4] space-y-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-[#191817]">
                            {st.step_order}. {st.title}
                          </span>
                          <div className="flex items-center gap-1.5">
                            <span className="text-[10px] px-1.5 py-0.5 rounded bg-white border border-black/10 text-neutral-700">
                              {st.specialist_agent}
                            </span>
                            <span
                              className={`text-[10px] px-1.5 py-0.5 rounded border ${
                                STATUS_BADGE[st.status] || STATUS_BADGE.SUBMITTED
                              }`}
                            >
                              {st.status}
                            </span>
                          </div>
                        </div>
                        <p className="text-xs text-neutral-600">{st.description}</p>
                        {st.depends_on_step_ids.length > 0 && (
                          <div className="text-[11px] text-neutral-500">
                            Depends on:{" "}
                            {st.depends_on_step_ids
                              .map((depId) => {
                                const dep = detail.steps.find((s) => s.id === depId);
                                return dep ? `Step ${dep.step_order} (${dep.specialist_agent})` : depId;
                              })
                              .join(", ")}
                          </div>
                        )}
                        {st.error_message && (
                          <div className="text-[11px] text-red-700 bg-red-50 border border-red-200 rounded px-2 py-1">
                            Error: {st.error_message}
                          </div>
                        )}
                        {st.output_payload && (
                          <pre className="text-[11px] bg-white border border-black/10 rounded p-2 overflow-x-auto max-h-40">
                            {JSON.stringify(st.output_payload, null, 2)}
                          </pre>
                        )}
                      </div>
                    ))}
                  </div>
                </div>

                {/* Execution Audit History */}
                <div className="bg-white border border-black/10 rounded-xl p-5 space-y-2">
                  <h4 className="text-sm font-semibold text-[#191817]">Execution Audit History</h4>
                  <div className="space-y-1.5 max-h-60 overflow-y-auto">
                    {detail.activity.map((log) => (
                      <div key={log.id} className="text-xs flex items-start justify-between gap-3 border-b border-black/5 pb-1.5">
                        <div>
                          <span className="font-medium text-[#191817]">[{log.actor_id}]</span>{" "}
                          <span className="text-neutral-700">{log.message}</span>
                        </div>
                        <span className="text-[10px] text-neutral-400 shrink-0">
                          {log.event_type}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </>
            ) : (
              <div className="bg-white border border-black/10 rounded-xl p-8 text-center text-xs text-neutral-500">
                Select a task from the Task Monitor or submit a new objective above.
              </div>
            )}
          </div>
        </div>
      )}
      {activeTab === "schedules" && (
        <div className="space-y-4">
          <div className="bg-white border border-black/10 rounded-xl p-4 flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="text-xs font-semibold uppercase tracking-wider text-neutral-500">
                UCG Local Device Integration Status
              </div>
              <div className="text-sm font-medium text-[#191817] mt-0.5">
                {scheduling?.integrationStatus.ucg_connected
                  ? `Connected (${scheduling.integrationStatus.connected_devices.length} active macOS/local daemon)`
                  : "Disconnected — Pair & start STAGE Local Daemon to sync Apple Calendar and Reminders"}
              </div>
            </div>
            <span
              className={`text-xs px-2.5 py-1 rounded-full border ${
                scheduling?.integrationStatus.ucg_connected
                  ? "bg-[#2D6638]/10 text-[#2D6638] border-[#2D6638]/30"
                  : "bg-amber-50 text-amber-800 border-amber-200"
              }`}
            >
              {scheduling?.integrationStatus.ucg_connected ? "UCG Online" : "UCG Offline"}
            </span>
          </div>

          {!scheduling || scheduling.schedules.length === 0 ? (
            <div className="bg-white border border-black/10 rounded-xl p-6 text-sm text-neutral-500">
              No autonomous schedules generated yet. Load the December 20 preset above to create a schedule.
            </div>
          ) : (
            scheduling.schedules.map(({ schedule, items }) => (
              <div key={schedule.id} className="bg-white border border-black/10 rounded-xl p-5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-black/10 pb-3">
                  <div>
                    <h3 className="text-base font-semibold text-[#191817]">{schedule.title}</h3>
                    <p className="text-xs text-neutral-500">
                      Anchor: {new Date(schedule.anchor_at).toLocaleString()} ({schedule.timezone}) · Status: {schedule.status}
                    </p>
                    {schedule.clarification_question && (
                      <p className="text-xs text-[#C85A32] mt-1">{schedule.clarification_question}</p>
                    )}
                  </div>
                </div>
                <div className="space-y-2">
                  {items.map((item) => (
                    <div key={item.id} className="p-3 rounded-lg border border-black/10 bg-[#FAF8F4] flex flex-col md:flex-row md:items-center justify-between gap-2">
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-semibold text-[#191817]">{item.title}</span>
                          <span className="text-[10px] px-2 py-0.5 rounded bg-white border border-black/10">
                            {item.item_type} · {item.target_adapter}
                          </span>
                          <span className={`text-[10px] px-2 py-0.5 rounded border ${STATUS_BADGE[item.sync_status] || "bg-neutral-100"}`}>
                            {item.sync_status}
                          </span>
                          {item.conflict_detected && (
                            <span className="text-[10px] px-2 py-0.5 rounded bg-red-50 text-red-700 border border-red-200">
                              Calendar Conflict Detected
                            </span>
                          )}
                        </div>
                        <div className="text-[11px] text-neutral-600">
                          Due: {new Date(item.scheduled_at).toLocaleString()}
                          {item.external_calendar_id && ` · Cal ID: ${item.external_calendar_id}`}
                          {item.external_reminder_id && ` · Rem ID: ${item.external_reminder_id}`}
                          {item.internal_reminder_id && ` · Internal ID: ${item.internal_reminder_id}`}
                        </div>
                        {item.last_error && (
                          <div className="text-[11px] text-red-700">Sync Error: {item.last_error}</div>
                        )}
                      </div>
                      <div className="flex gap-2 shrink-0">
                        {(item.sync_status === "FAILED" || item.sync_status === "APPROVED") && (
                          <button
                            onClick={async () => {
                              await api.syncAgenticScheduleItem(item.id);
                              await loadWorkspaceData();
                            }}
                            className="px-2.5 py-1 rounded bg-[#191817] text-white text-[11px]"
                          >
                            Retry Sync
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {activeTab === "comms" && (
        <div className="space-y-4">
          <div className="bg-white border border-black/10 rounded-xl p-4 flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="text-xs font-semibold uppercase tracking-wider text-neutral-500">
                Connected Email Provider (Gmail OAuth2)
              </div>
              {comms && comms.accounts.length > 0 ? (
                <div className="space-y-1 mt-1">
                  {comms.accounts.map((acc) => (
                    <div key={acc.id} className="flex items-center gap-2 text-xs">
                      <span className="font-medium text-[#191817]">{acc.account_email}</span>
                      <span className="px-2 py-0.5 rounded bg-[#FAF8F4] border border-black/10 text-[10px]">
                        {acc.provider} · {acc.status}
                      </span>
                      {acc.status === "CONNECTED" && (
                        <>
                          <button
                            onClick={async () => {
                              await api.syncCommsInbox(acc.id);
                              await loadWorkspaceData();
                            }}
                            className="text-[11px] text-[#2D6638] underline"
                          >
                            Sync Inbox
                          </button>
                          <button
                            onClick={async () => {
                              await api.revokeCommsAccount(acc.id);
                              await loadWorkspaceData();
                            }}
                            className="text-[11px] text-red-700 underline"
                          >
                            Disconnect
                          </button>
                        </>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-neutral-600 mt-0.5">
                  No Gmail OAuth account connected. Connect via OAuth2 before dispatching external emails.
                </p>
              )}
            </div>
            <button
              type="button"
              onClick={async () => {
                await initiateGmailOAuth({ returnPath: "/dashboard/command" });
              }}
              className="px-3 py-1.5 rounded-lg bg-[#191817] hover:bg-[#C85A32] text-white text-xs font-semibold"
            >
              {comms && comms.accounts.some((a) => a.status === "CONNECTED")
                ? "Reconnect Gmail"
                : "Connect Gmail"}
            </button>
          </div>

          <div className="bg-white border border-black/10 rounded-xl p-5 space-y-3">
            <h3 className="text-sm font-semibold text-[#191817]">
              Compose Correspondence Draft (with Secure MIME Attachments)
            </h3>
            {draftError && (
              <div className="p-2.5 rounded-lg bg-red-50 border border-red-200 text-xs text-red-700">
                {draftError}
              </div>
            )}
            <form onSubmit={handleCreateCommsDraft} className="space-y-3">
              <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                <select
                  value={draftRecipientType}
                  onChange={(e) => setDraftRecipientType(e.target.value)}
                  className="px-3 py-2 rounded-lg border border-black/15 text-xs bg-white"
                >
                  <option value="venue">Venue</option>
                  <option value="performer">Performer</option>
                  <option value="cause">Cause</option>
                  <option value="civic_authority">Civic Authority</option>
                </select>
                <input
                  type="text"
                  required
                  value={draftRecipientName}
                  onChange={(e) => setDraftRecipientName(e.target.value)}
                  placeholder="Recipient name"
                  className="px-3 py-2 rounded-lg border border-black/15 text-xs"
                />
                <input
                  type="email"
                  required
                  value={draftRecipientEmail}
                  onChange={(e) => setDraftRecipientEmail(e.target.value)}
                  placeholder="Recipient email"
                  className="px-3 py-2 rounded-lg border border-black/15 text-xs"
                />
              </div>
              <input
                type="text"
                required
                value={draftSubject}
                onChange={(e) => setDraftSubject(e.target.value)}
                placeholder="Email subject"
                className="w-full px-3 py-2 rounded-lg border border-black/15 text-xs"
              />
              <textarea
                rows={3}
                required
                value={draftBody}
                onChange={(e) => setDraftBody(e.target.value)}
                placeholder="Email message body"
                className="w-full px-3 py-2 rounded-lg border border-black/15 text-xs"
              />
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label className="inline-flex items-center gap-2 text-xs text-neutral-700 cursor-pointer">
                  <span className="px-2.5 py-1 rounded border border-black/15 bg-[#FAF8F4] hover:bg-neutral-100">
                    Add Attachments (PDF, Image, Text, Office)
                  </span>
                  <input
                    type="file"
                    multiple
                    onChange={handleDraftFilesSelected}
                    className="hidden"
                  />
                </label>
                <button
                  type="submit"
                  disabled={draftSaving}
                  className="px-3 py-1.5 rounded-lg bg-[#191817] text-white text-xs disabled:opacity-50"
                >
                  {draftSaving ? "Validating & Saving..." : "Save Draft for Approval"}
                </button>
              </div>
              {draftAttachments.length > 0 && (
                <div className="space-y-1 pt-1">
                  {draftAttachments.map((att, idx) => (
                    <div
                      key={`${att.filename}-${idx}`}
                      className="flex items-center justify-between px-2.5 py-1.5 rounded bg-[#FAF8F4] border border-black/10 text-[11px]"
                    >
                      <span>
                        <strong>{att.filename}</strong> · {att.mime_type} · {formatBytes(att.size_bytes)}
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setDraftAttachments((prev) => prev.filter((_, i) => i !== idx))
                        }
                        className="text-red-700 hover:underline"
                      >
                        Remove
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </form>
          </div>

          <div className="bg-white border border-black/10 rounded-xl p-5 space-y-3">
            <h3 className="text-sm font-semibold text-[#191817]">
              Correspondence Drafts, Sent Messages & Incoming Replies
            </h3>
            {!comms || comms.messages.length === 0 ? (
              <p className="text-xs text-neutral-500">No correspondence recorded yet.</p>
            ) : (
              <div className="space-y-2">
                {comms.messages.map((m) => (
                  <div key={m.id} className="p-3 rounded-lg border border-black/10 bg-[#FAF8F4] space-y-1">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-semibold text-[#191817]">{m.subject}</span>
                        <span className="text-[10px] px-2 py-0.5 rounded bg-white border border-black/10">
                          {m.direction} · {m.recipient_type}
                        </span>
                        <span className={`text-[10px] px-2 py-0.5 rounded border ${STATUS_BADGE[m.status] || "bg-neutral-100"}`}>
                          {m.status}
                        </span>
                      </div>
                      {(m.status === "APPROVED" || m.status === "FAILED") && (
                        <button
                          onClick={async () => {
                            await api.sendAgenticMessage(m.id);
                            await loadWorkspaceData();
                          }}
                          className="px-2.5 py-1 rounded bg-[#191817] text-white text-[11px]"
                        >
                          {m.status === "FAILED" ? "Retry Send" : "Send Now"}
                        </button>
                      )}
                    </div>
                    <div className="text-[11px] text-neutral-600">
                      To/From: {m.recipient_name || ""} ({m.recipient_email || "missing email"})
                      {m.provider_message_id && ` · Provider ID: ${m.provider_message_id}`}
                    </div>
                    {Array.isArray(m.attachments_json) && m.attachments_json.length > 0 && (
                      <div className="pt-1 space-y-1">
                        {m.attachments_json.map((att, idx) => (
                          <div
                            key={`${att.attachment_id || att.filename}-${idx}`}
                            className="flex items-center justify-between px-2 py-1 rounded bg-white border border-black/10 text-[11px] text-neutral-700"
                          >
                            <span>
                              {att.filename} · {att.mime_type} · {formatBytes(Number(att.size_bytes || 0))}
                            </span>
                            {(m.status === "DRAFTED" ||
                              m.status === "AWAITING_APPROVAL" ||
                              m.status === "APPROVED") &&
                              att.attachment_id && (
                                <button
                                  type="button"
                                  onClick={async () => {
                                    await api.removeAgenticCommsAttachment(m.id, att.attachment_id);
                                    await loadWorkspaceData();
                                  }}
                                  className="text-red-700 hover:underline"
                                >
                                  Remove
                                </button>
                              )}
                          </div>
                        ))}
                      </div>
                    )}
                    {m.response_summary && (
                      <div className="text-[11px] text-[#2D6638]">
                        Reply Summary ({m.classification}): {m.response_summary}
                      </div>
                    )}
                    {m.last_error && (
                      <div className="text-[11px] text-red-700">Dispatch Error: {m.last_error}</div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="bg-white border border-black/10 rounded-xl p-5 space-y-2">
            <h3 className="text-sm font-semibold text-[#191817]">Scheduled Follow-ups</h3>
            {!comms || comms.followups.length === 0 ? (
              <p className="text-xs text-neutral-500">No active follow-ups scheduled.</p>
            ) : (
              comms.followups.map((f) => (
                <div key={f.id} className="text-xs flex items-center justify-between border-b border-black/5 pb-1.5">
                  <span>
                    Message {f.message_id} · Due: {new Date(f.due_at).toLocaleString()} (Attempts: {f.attempt_count}/{f.max_followups})
                  </span>
                  <span className="px-2 py-0.5 rounded bg-[#FAF8F4] border border-black/10 text-[10px]">
                    {f.status}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {activeTab === "civic" && (
        <div className="space-y-4">
          {civicCases.length === 0 ? (
            <div className="bg-white border border-black/10 rounded-xl p-6 text-sm text-neutral-500">
              No civic permission cases yet. Submit an event objective to run CivicAssist assessment.
            </div>
          ) : (
            civicCases.map((c) => (
              <div key={c.id} className="bg-white border border-black/10 rounded-xl p-5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-black/10 pb-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <h3 className="text-base font-semibold text-[#191817]">{c.title}</h3>
                      <span className={`text-[10px] px-2 py-0.5 rounded border ${STATUS_BADGE[c.status] || "bg-neutral-100"}`}>
                        {c.status}
                      </span>
                    </div>
                    <p className="text-xs text-neutral-600 mt-0.5">
                      City: {c.city || "Unspecified"} · Jurisdiction: {c.jurisdiction || "Unknown"} · Authority: {c.authority_name || "Unverified"}
                    </p>
                  </div>
                  <button
                    onClick={async () => {
                      await api.prepareCivicCorrespondence(c.id);
                      await loadWorkspaceData();
                    }}
                    className="px-3 py-1.5 rounded-lg bg-[#191817] text-white text-xs"
                  >
                    Prepare Enquiry Draft
                  </button>
                </div>

                {c.missing_information_json.length > 0 && (
                  <div className="p-3 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-900 space-y-1">
                    <div className="font-semibold">Missing Information / Verification Required:</div>
                    <ul className="list-disc pl-4 space-y-0.5">
                      {c.missing_information_json.map((m, i) => (
                        <li key={i}>{m}</li>
                      ))}
                    </ul>
                  </div>
                )}

                <div className="space-y-2">
                  <div className="text-xs font-semibold uppercase tracking-wider text-neutral-500">
                    Assessed Requirements & Source Attribution
                  </div>
                  {c.requirements_json.map((req, idx) => (
                    <div key={idx} className="p-3 rounded-lg border border-black/10 bg-[#FAF8F4] space-y-1">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-[#191817]">{req.name}</span>
                        <span className="text-[10px] px-2 py-0.5 rounded bg-white border border-black/10">
                          {req.applicability_status} (conf: {req.confidence})
                        </span>
                      </div>
                      <div className="text-[11px] text-neutral-600">
                        Source: {req.supporting_document || "No verified corpus document"}
                      </div>
                      {req.source_excerpt && (
                        <p className="text-[11px] text-neutral-700 italic">“{req.source_excerpt}”</p>
                      )}
                    </div>
                  ))}
                </div>

                <div className="space-y-1">
                  <div className="text-xs font-semibold uppercase tracking-wider text-neutral-500">
                    Document Checklist
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {c.required_documents_json.map((doc, idx) => (
                      <span key={idx} className="text-[11px] px-2.5 py-1 rounded bg-[#FAF8F4] border border-black/10">
                        {doc.name} ({doc.status})
                      </span>
                    ))}
                  </div>
                </div>
              </div>
            ))
          )}
        </div>
      )}

    </div>
  );
}
