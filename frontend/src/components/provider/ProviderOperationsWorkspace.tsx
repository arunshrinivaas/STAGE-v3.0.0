"use client";

import React, { useEffect, useState } from "react";
import { api } from "@/services/api";
import { StageVenue } from "@/types";
import { getBookingRequestBadgeMeta, getComplianceBadgeMeta } from "@/lib/providerOpsStatus";

interface Props {
  venues: StageVenue[];
}

export function ProviderOperationsWorkspace({ venues }: Props) {
  const [selectedVenueId, setSelectedVenueId] = useState<string>(venues[0]?.id || "");
  const [profile, setProfile] = useState<Record<string, any> | null>(null);
  const [availability, setAvailability] = useState<{ recurring_rules: any[]; active_slots: any[] }>({
    recurring_rules: [],
    active_slots: [],
  });
  const [bookingRequests, setBookingRequests] = useState<any[]>([]);
  const [compliance, setCompliance] = useState<Record<string, any> | null>(null);
  const [checklists, setChecklists] = useState<any[]>([]);
  const [staffTasks, setStaffTasks] = useState<any[]>([]);
  const [settlements, setSettlements] = useState<Record<string, any> | null>(null);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  // Profile / Autonomy form state
  const [setupBuffer, setSetupBuffer] = useState<number>(60);
  const [teardownBuffer, setTeardownBuffer] = useState<number>(45);
  const [autoBlockConfirmed, setAutoBlockConfirmed] = useState<boolean>(true);
  const [requireCommercialApproval, setRequireCommercialApproval] = useState<boolean>(true);

  // Quick action forms
  const [docTitle, setDocTitle] = useState("");
  const [docExpiry, setDocExpiry] = useState("");
  const [taskTitle, setTaskTitle] = useState("");
  const [taskAssignee, setTaskAssignee] = useState("");
  const [approvalId, setApprovalId] = useState("");

  useEffect(() => {
    if (!selectedVenueId && venues.length > 0) {
      setSelectedVenueId(venues[0].id);
    }
  }, [venues, selectedVenueId]);

  const loadWorkspace = async (vid: string) => {
    if (!vid) return;
    setLoading(true);
    setErrorMsg(null);
    try {
      const [profRes, availRes, breqRes, compRes, chkRes, taskRes, finRes] = await Promise.all([
        api.getProviderVenueProfile(vid),
        api.listProviderAvailability(vid),
        api.listProviderBookingRequests(vid),
        api.getProviderCompliance(vid),
        api.listProviderChecklists(vid),
        api.listProviderStaffTasks(vid),
        api.getProviderSettlements(vid),
      ]);
      setProfile(profRes.profile);
      if (profRes.profile) {
        setSetupBuffer(profRes.profile.setup_buffer_minutes ?? 60);
        setTeardownBuffer(profRes.profile.teardown_buffer_minutes ?? 45);
        const ap = profRes.profile.autonomy_policy_json || {};
        setAutoBlockConfirmed(ap.auto_block_confirmed_slots ?? true);
        setRequireCommercialApproval(ap.require_commercial_approval ?? true);
      }
      setAvailability(availRes);
      setBookingRequests(breqRes);
      setCompliance(compRes);
      setChecklists(chkRes);
      setStaffTasks(taskRes);
      setSettlements(finRes);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to load provider operations data.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (selectedVenueId) loadWorkspace(selectedVenueId);
  }, [selectedVenueId]);

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedVenueId) return;
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const saved = await api.upsertProviderVenueProfile(selectedVenueId, {
        setup_buffer_minutes: Number(setupBuffer),
        teardown_buffer_minutes: Number(teardownBuffer),
        autonomy_policy_json: {
          auto_block_confirmed_slots: autoBlockConfirmed,
          require_commercial_approval: requireCommercialApproval,
        },
      });
      setProfile(saved);
      setNoticeMsg("Saved venue operational profile & autonomy policy.");
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to save operational profile.");
    }
  };

  const handleAddCompliance = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedVenueId || !docTitle.trim()) return;
    setErrorMsg(null);
    try {
      await api.addProviderComplianceDoc(selectedVenueId, {
        doc_type: "venue_licence",
        title: docTitle.trim(),
        expiry_date: docExpiry || undefined,
      });
      setDocTitle("");
      setDocExpiry("");
      await loadWorkspace(selectedVenueId);
      setNoticeMsg("Added compliance document (status: UNVERIFIED until verified).");
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to add compliance document.");
    }
  };

  const handleCreateChecklist = async () => {
    if (!selectedVenueId) return;
    setErrorMsg(null);
    try {
      await api.createProviderChecklist(selectedVenueId, {
        title: "Event Infrastructure Readiness Checklist",
      });
      await loadWorkspace(selectedVenueId);
      setNoticeMsg("Generated infrastructure checklist.");
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to generate checklist.");
    }
  };

  const handleAddStaffTask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedVenueId || !taskTitle.trim() || !taskAssignee.trim()) return;
    setErrorMsg(null);
    try {
      await api.createProviderStaffTask(selectedVenueId, {
        title: taskTitle.trim(),
        assignee_name: taskAssignee.trim(),
        category: "setup",
      });
      setTaskTitle("");
      setTaskAssignee("");
      await loadWorkspace(selectedVenueId);
      setNoticeMsg("Assigned staff task.");
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to create staff task.");
    }
  };

  if (venues.length === 0) {
    return (
      <div className="p-8 bg-white rounded-2xl border border-dashed border-[#E8E5DC] text-center text-xs text-[#6B665E]">
        Register a venue first to access Autonomous Stage Provider Operations.
      </div>
    );
  }

  return (
    <div className="space-y-6 animate-in fade-in duration-200">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="font-editorial text-xl sm:text-2xl font-medium text-[#191817]">
            Autonomous Stage Provider Operations
          </h2>
          <p className="text-xs text-[#6B665E]">
            Operational profile, conflict-free availability, approval-gated bookings, compliance, checklists, staff tasks, and Model 1/2/3 settlements.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={selectedVenueId}
            onChange={(e) => setSelectedVenueId(e.target.value)}
            className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-white text-xs"
          >
            {venues.map((v) => (
              <option key={v.id} value={v.id}>
                {v.name} ({v.location.city})
              </option>
            ))}
          </select>
          <button
            onClick={() => loadWorkspace(selectedVenueId)}
            className="px-4 py-2 rounded-full border border-[#E8E5DC] text-xs font-medium hover:bg-[#F4F2EC]"
          >
            {loading ? "Loading..." : "Refresh"}
          </button>
        </div>
      </div>

      {errorMsg && <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-800">{errorMsg}</div>}
      {noticeMsg && <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-xs text-emerald-800">{noticeMsg}</div>}

      {/* Operational Profile & Autonomy Policy */}
      <form onSubmit={handleSaveProfile} className="p-5 bg-white rounded-2xl border border-[#E8E5DC] space-y-4">
        <div className="text-sm font-semibold text-[#191817]">
          Operational Profile & Autonomy Policy {profile ? "" : "(Not yet configured)"}
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
          <label className="space-y-1">
            <span className="text-[#6B665E]">Setup Buffer (mins)</span>
            <input
              type="number"
              value={setupBuffer}
              onChange={(e) => setSetupBuffer(Number(e.target.value))}
              className="w-full px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
            />
          </label>
          <label className="space-y-1">
            <span className="text-[#6B665E]">Teardown Buffer (mins)</span>
            <input
              type="number"
              value={teardownBuffer}
              onChange={(e) => setTeardownBuffer(Number(e.target.value))}
              className="w-full px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
            />
          </label>
          <label className="flex items-center gap-2 pt-5">
            <input type="checkbox" checked={autoBlockConfirmed} onChange={(e) => setAutoBlockConfirmed(e.target.checked)} />
            <span>Auto-block confirmed booking slots</span>
          </label>
          <label className="flex items-center gap-2 pt-5">
            <input
              type="checkbox"
              checked={requireCommercialApproval}
              onChange={(e) => setRequireCommercialApproval(e.target.checked)}
            />
            <span>Require approval for commercial terms</span>
          </label>
        </div>
        <button type="submit" className="px-4 py-2 rounded-full bg-[#191817] text-white text-xs font-medium hover:bg-[#333]">
          Save Operational Profile
        </button>
      </form>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Booking Requests & Conflict-Safe Availability */}
        <div className="p-5 bg-white rounded-2xl border border-[#E8E5DC] space-y-4">
          <div className="flex items-center justify-between">
            <div className="text-sm font-semibold text-[#191817]">
              Booking Requests ({bookingRequests.length}) & Active Slots ({availability.active_slots.length})
            </div>
          </div>
          <div className="flex items-center gap-2 text-xs">
            <input
              type="text"
              value={approvalId}
              onChange={(e) => setApprovalId(e.target.value)}
              placeholder="Provider Approval ID (required to confirm)"
              className="flex-1 px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
            />
          </div>
          {bookingRequests.length === 0 ? (
            <div className="text-xs text-[#6B665E]">No venue booking requests yet.</div>
          ) : (
            <div className="space-y-2">
              {bookingRequests.map((br) => {
                const meta = getBookingRequestBadgeMeta(br.status);
                return (
                  <div key={br.id} className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC] text-xs space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-[#191817]">{br.title}</span>
                      <span className={`px-2 py-0.5 rounded-full text-[10px] font-medium border ${meta.badgeClass}`}>
                        {meta.label}
                      </span>
                    </div>
                    <div className="text-[11px] text-[#6B665E]">
                      {br.start_utc} → {br.end_utc}
                    </div>
                    {br.status !== "CONFIRMED" && br.status !== "CANCELLED" && (
                      <div className="flex gap-2">
                        <button
                          type="button"
                          onClick={async () => {
                            try {
                              await api.confirmProviderBookingRequest(br.id, approvalId || undefined);
                              await loadWorkspace(selectedVenueId);
                              setNoticeMsg(`Confirmed booking ${br.id}.`);
                            } catch (err: any) {
                              setErrorMsg(err?.message || "Confirmation blocked.");
                            }
                          }}
                          className="px-3 py-1 rounded-full bg-[#C85A32] text-white text-[11px]"
                        >
                          Confirm (Approval-Gated)
                        </button>
                        <button
                          type="button"
                          onClick={async () => {
                            await api.cancelProviderBookingRequest(br.id);
                            await loadWorkspace(selectedVenueId);
                          }}
                          className="px-3 py-1 rounded-full border border-[#E8E5DC] text-[11px]"
                        >
                          Cancel
                        </button>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Compliance & Licences */}
        <div className="p-5 bg-white rounded-2xl border border-[#E8E5DC] space-y-4">
          <div className="text-sm font-semibold text-[#191817]">
            Venue Compliance & Licences ({compliance?.total_documents ?? 0})
          </div>
          {compliance?.disclaimer && (
            <div className="p-2.5 rounded-xl bg-amber-50 border border-amber-200 text-[11px] text-amber-900">
              {compliance.disclaimer}
            </div>
          )}
          <form onSubmit={handleAddCompliance} className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
            <input
              type="text"
              value={docTitle}
              onChange={(e) => setDocTitle(e.target.value)}
              placeholder="Licence title (e.g. Fire NOC)"
              className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
            />
            <input
              type="date"
              value={docExpiry}
              onChange={(e) => setDocExpiry(e.target.value)}
              className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
            />
            <button type="submit" className="px-3 py-2 rounded-full bg-[#191817] text-white font-medium">
              Add Document
            </button>
          </form>
          <div className="space-y-2">
            {(compliance?.documents || []).map((doc: any) => {
              const meta = getComplianceBadgeMeta(doc.verification_status);
              return (
                <div key={doc.id} className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC] text-xs flex items-center justify-between">
                  <div>
                    <div className="font-medium text-[#191817]">{doc.title}</div>
                    <div className="text-[11px] text-[#6B665E]">Expiry: {doc.expiry_date || "Not specified"}</div>
                  </div>
                  <span className={`px-2 py-0.5 rounded-full text-[10px] font-medium border ${meta.badgeClass}`}>
                    {meta.label}
                  </span>
                </div>
              );
            })}
          </div>
        </div>

        {/* Infrastructure Checklists & Staff Tasks */}
        <div className="p-5 bg-white rounded-2xl border border-[#E8E5DC] space-y-4">
          <div className="flex items-center justify-between">
            <div className="text-sm font-semibold text-[#191817]">
              Infrastructure Checklists ({checklists.length}) & Staff Tasks ({staffTasks.length})
            </div>
            <button
              type="button"
              onClick={handleCreateChecklist}
              className="px-3 py-1.5 rounded-full border border-[#E8E5DC] text-xs font-medium hover:bg-[#F4F2EC]"
            >
              Generate Checklist
            </button>
          </div>
          <form onSubmit={handleAddStaffTask} className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
            <input
              type="text"
              value={taskTitle}
              onChange={(e) => setTaskTitle(e.target.value)}
              placeholder="Staff task title"
              className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
            />
            <input
              type="text"
              value={taskAssignee}
              onChange={(e) => setTaskAssignee(e.target.value)}
              placeholder="Assignee name"
              className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
            />
            <button type="submit" className="px-3 py-2 rounded-full bg-[#C85A32] text-white font-medium">
              Assign Task
            </button>
          </form>
          {staffTasks.map((t) => (
            <div key={t.id} className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC] text-xs flex items-center justify-between">
              <div>
                <div className="font-medium text-[#191817]">{t.title}</div>
                <div className="text-[11px] text-[#6B665E]">
                  Assignee: {t.assignee_name} · Status: {t.status}
                </div>
              </div>
              {t.status !== "COMPLETED" && (
                <button
                  type="button"
                  onClick={async () => {
                    await api.updateProviderStaffTaskStatus(t.id, "COMPLETED");
                    await loadWorkspace(selectedVenueId);
                  }}
                  className="px-3 py-1 rounded-full bg-emerald-600 text-white text-[11px]"
                >
                  Confirm Done
                </button>
              )}
            </div>
          ))}
        </div>

        {/* Financial Settlements (Model 1/2/3) */}
        <div className="p-5 bg-white rounded-2xl border border-[#E8E5DC] space-y-4">
          <div className="text-sm font-semibold text-[#191817]">
            Financial Settlements (Deterministic Ledger)
          </div>
          {settlements && (
            <div className="space-y-3 text-xs">
              <div className="grid grid-cols-3 gap-2">
                <div className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC]">
                  <div className="text-[11px] text-[#6B665E]">Venue Revenue (Model 1 15%)</div>
                  <div className="text-sm font-semibold text-[#191817]">${settlements.total_venue_revenue}</div>
                </div>
                <div className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC]">
                  <div className="text-[11px] text-[#6B665E]">Cause Allocation</div>
                  <div className="text-sm font-semibold text-[#191817]">${settlements.total_cause_allocation}</div>
                </div>
                <div className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC]">
                  <div className="text-[11px] text-[#6B665E]">Performer Allocation</div>
                  <div className="text-sm font-semibold text-[#191817]">${settlements.total_performer_allocation}</div>
                </div>
              </div>
              <div className="text-[11px] text-[#6B665E]">{settlements.notice}</div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
