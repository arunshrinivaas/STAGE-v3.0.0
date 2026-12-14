"use client";

import React, { useCallback, useEffect, useState } from "react";
import { api } from "@/services/api";
import { initiateGmailOAuth } from "@/lib/gmailOAuth";

interface AutonomousJourneyPanelProps {
  bookingId: string;
  compact?: boolean;
}

const STATUS_BADGE: Record<string, string> = {
  AWAITING_APPROVAL: "bg-amber-100 text-amber-900 border-amber-300",
  EXECUTING: "bg-blue-100 text-blue-900 border-blue-300",
  SYNCHRONIZED: "bg-emerald-100 text-emerald-900 border-emerald-300",
  PARTIAL_ATTENTION: "bg-orange-100 text-orange-900 border-orange-300",
  CANCELLED: "bg-slate-200 text-slate-800 border-slate-300",
  FAILED: "bg-red-100 text-red-900 border-red-300",
  UNKNOWN_OUTCOME: "bg-red-100 text-red-900 border-red-300",
  COMPLETED: "bg-emerald-100 text-emerald-900 border-emerald-300",
  PENDING_APPROVAL: "bg-amber-100 text-amber-900 border-amber-300",
  REQUIRES_PERMISSION: "bg-orange-100 text-orange-900 border-orange-300",
  RETRY_PENDING: "bg-yellow-100 text-yellow-900 border-yellow-300",
  SKIPPED: "bg-slate-100 text-slate-600 border-slate-200",
};

const APP_LABEL: Record<string, string> = {
  calendar: "macOS Calendar",
  reminders: "macOS Reminders",
  notes: "macOS Notes",
  maps: "Apple Maps",
  gmail: "Gmail",
};

function formatActionStatusLabel(act: any): string {
  switch (act?.status) {
    case "COMPLETED":
      return "Completed";
    case "RUNNING":
    case "APPROVED":
      return "In progress";
    case "PENDING_APPROVAL":
      return "Awaiting authorization";
    case "REQUIRES_PERMISSION":
      if (act?.requires_location) return "Awaiting location permission";
      if (act?.requires_os_permission) return "Awaiting device connection";
      return "Awaiting authorization";
    case "RETRY_PENDING":
      return "Retry scheduled";
    case "FAILED":
      return "Failed";
    case "SKIPPED":
      return "Not applicable";
    default:
      return String(act?.status || "").replace(/_/g, " ");
  }
}

export function AutonomousJourneyPanel({ bookingId, compact = false }: AutonomousJourneyPanelProps) {
  const [detail, setDetail] = useState<any | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [showCustomise, setShowCustomise] = useState(false);
  const [origins, setOrigins] = useState<any[]>([]);
  const [showTravelEdit, setShowTravelEdit] = useState(false);
  const [originInput, setOriginInput] = useState("");
  const [saveOriginConsent, setSaveOriginConsent] = useState(false);
  const [bufferInput, setBufferInput] = useState<number>(30);
  const [modeInput, setModeInput] = useState<string>("driving");

  const loadJourney = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      let data: any;
      try {
        data = await api.getJourneyDetail(bookingId);
      } catch {
        data = await api.prepareJourney(bookingId);
      }
      setDetail(data);
      setBufferInput(Number(data?.journey?.arrival_buffer_min || 30));
      setModeInput(String(data?.journey?.travel_mode || "driving"));
      setOriginInput(String(data?.journey?.origin_label || ""));
      try {
        const savedOrigins = await api.listTravelOrigins();
        setOrigins(Array.isArray(savedOrigins) ? savedOrigins : []);
      } catch {
        // Non-fatal if user has no saved origins yet
      }
      const pending = (data?.actions || [])
        .filter((a: any) => a.status === "PENDING_APPROVAL")
        .map((a: any) => a.id);
      setSelectedIds(pending);
    } catch (err: any) {
      setErrorMsg(err?.message || "Unable to load autonomous event itinerary.");
    } finally {
      setLoading(false);
    }
  }, [bookingId]);

  useEffect(() => {
    loadJourney();
  }, [loadJourney]);

  const handleConnectGmail = async () => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await initiateGmailOAuth();
    } catch (err: any) {
      setErrorMsg(err?.message || "Unable to start Gmail OAuth connection.");
      setBusy(false);
    }
  };

  const handleDisconnectGmail = async (accountId: string) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await api.revokeCommsAccount(accountId);
      await loadJourney();
    } catch (err: any) {
      setErrorMsg(err?.message || "Unable to disconnect Gmail account.");
    } finally {
      setBusy(false);
    }
  };

  const handleDecision = async (decision: "approved_all" | "approved_selected" | "deferred") => {
    if (!detail?.journey?.id) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const updated = await api.approveJourney(
        detail.journey.id,
        decision,
        decision === "approved_selected" ? selectedIds : undefined
      );
      setDetail(updated);
      setShowCustomise(false);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to execute journey plan.");
    } finally {
      setBusy(false);
    }
  };

  const handleRefreshTravel = async (selectedOriginId?: string) => {
    if (!detail?.journey?.id) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      if (saveOriginConsent && originInput.trim() && !selectedOriginId) {
        await api.saveTravelOrigin({
          origin_type: "custom",
          label: originInput.trim().slice(0, 60),
          address: originInput.trim(),
          is_default: true,
          consent_granted: true,
        });
      }
      const updated = await api.refreshJourneyTravel(detail.journey.id, {
        origin_id: selectedOriginId,
        origin_label: selectedOriginId ? undefined : originInput.trim() || undefined,
        arrival_buffer_min: bufferInput,
        travel_mode: modeInput,
      });
      setDetail(updated);
      setShowTravelEdit(false);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to refresh travel estimate.");
    } finally {
      setBusy(false);
    }
  };

  const handleRetry = async () => {
    if (!detail?.journey?.id) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const updated = await api.retryJourney(detail.journey.id);
      setDetail(updated);
    } catch (err: any) {
      setErrorMsg(err?.message || "Retry failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async () => {
    if (!detail?.journey?.id) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const updated = await api.revokeJourneyConsent(detail.journey.id);
      setDetail(updated);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to revoke consent.");
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="rounded-xl border border-[#E8E5DC] bg-[#FAF8F4] p-4 text-xs text-[#6B655B]">
        Preparing your autonomous event itinerary...
      </div>
    );
  }

  if (!detail?.journey) {
    return errorMsg ? (
      <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
        {errorMsg}
      </div>
    ) : null;
  }

  const { journey, actions = [], audit_logs = [], gmail_account: gmailAccount = null, execution_metrics: execMetrics = null } = detail;
  const hasPendingApproval = actions.some((a: any) => a.status === "PENDING_APPROVAL");
  const hasRetryable = actions.some((a: any) =>
    ["RETRY_PENDING", "FAILED", "REQUIRES_PERMISSION"].includes(a.status)
  );

  return (
    <div
      data-testid="autonomous-journey-panel"
      className="rounded-2xl border border-[#E2DDD2] bg-white p-4 sm:p-5 space-y-4 text-xs"
    >
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="text-[11px] font-bold uppercase tracking-wider text-[#C85A32]">
            Autonomous Event Journey
          </div>
          <h3 className="text-sm sm:text-base font-bold text-[#191817] mt-0.5">
            {journey.status === "AWAITING_APPROVAL"
              ? "Your booking is confirmed. STAGE has prepared your event itinerary."
              : `${journey.event_title} (${journey.booking_code})`}
          </h3>
          <p className="text-[#6B655B] mt-0.5">
            {journey.venue_address || journey.venue_name} · Recommended arrival:{" "}
            {journey.recommended_arrival_iso
              ? new Date(journey.recommended_arrival_iso).toLocaleString()
              : journey.event_start_iso}
          </p>
        </div>
        <span
          data-testid="journey-status-badge"
          className={`px-2.5 py-1 rounded-full border font-semibold text-[11px] ${
            STATUS_BADGE[journey.status] || "bg-slate-100 text-slate-800 border-slate-200"
          }`}
        >
          {journey.status.replace(/_/g, " ")}
        </span>
      </div>

      {errorMsg && (
        <div role="alert" className="px-3 py-2 rounded-lg bg-red-50 border border-red-200 text-red-800">
          {errorMsg}
        </div>
      )}

      {/* Gmail Connection Status & OAuth Controls */}
      <div
        data-testid="journey-gmail-connection"
        className="rounded-xl bg-[#FAF8F4] border border-[#E8E5DC] p-3 flex flex-wrap items-center justify-between gap-2"
      >
        <div>
          <div className="flex items-center gap-2">
            <span className="font-semibold text-[#191817]">Gmail Account</span>
            <span
              data-testid="journey-gmail-status"
              className={`px-2 py-0.5 rounded-full border text-[10px] font-semibold ${
                gmailAccount?.status === "CONNECTED"
                  ? "bg-emerald-100 text-emerald-900 border-emerald-300"
                  : gmailAccount?.status
                  ? "bg-amber-100 text-amber-900 border-amber-300"
                  : "bg-slate-100 text-slate-700 border-slate-300"
              }`}
            >
              {gmailAccount?.status || "NOT CONNECTED"}
            </span>
          </div>
          <div className="text-[11px] text-[#6B655B] mt-0.5">
            {gmailAccount?.status === "CONNECTED"
              ? `Connected as ${gmailAccount.account_email}. Approved journey emails are sent from this account.`
              : gmailAccount
              ? `${gmailAccount.account_email} is ${gmailAccount.status.toLowerCase()}. Reconnect Gmail to send booking emails.`
              : "Connect your Gmail account via OAuth2 so STAGE can send approved booking emails."}
          </div>
          {gmailAccount?.last_error && (
            <div className="text-[11px] text-amber-800 mt-0.5">{gmailAccount.last_error}</div>
          )}
        </div>
        <div className="flex items-center gap-2">
          {gmailAccount?.status === "CONNECTED" ? (
            <button
              type="button"
              disabled={busy}
              data-testid="journey-gmail-disconnect-btn"
              onClick={() => handleDisconnectGmail(gmailAccount.id)}
              className="px-2.5 py-1.5 rounded-lg border border-red-200 text-red-700 hover:bg-red-50 text-[11px] font-medium disabled:opacity-40"
            >
              Disconnect Gmail
            </button>
          ) : (
            <button
              type="button"
              disabled={busy}
              data-testid="journey-gmail-connect-btn"
              onClick={handleConnectGmail}
              className="px-3 py-1.5 rounded-lg bg-[#191817] hover:bg-[#C85A32] text-white text-[11px] font-semibold disabled:opacity-40"
            >
              {gmailAccount ? "Reconnect Gmail" : "Connect Gmail"}
            </button>
          )}
        </div>
      </div>

      {/* Travel & Route Intelligence Summary */}
      {(journey.maps_url || journey.travel_provenance_status) && (
        <div
          data-testid="journey-travel-intelligence"
          className="rounded-xl bg-[#FAF8F4] border border-[#E8E5DC] p-3 space-y-2"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="font-semibold text-[#191817]">Travel Intelligence</span>
              <span
                data-testid="travel-provenance-badge"
                className={`px-2 py-0.5 rounded-full border text-[10px] font-semibold ${
                  journey.travel_provenance_status === "LIVE"
                    ? "bg-emerald-100 text-emerald-900 border-emerald-300"
                    : journey.travel_provenance_status === "STALE"
                    ? "bg-amber-100 text-amber-900 border-amber-300"
                    : "bg-slate-100 text-slate-700 border-slate-300"
                }`}
              >
                {(journey.travel_provenance_status || "UNAVAILABLE").replace(/_/g, " ")}
              </span>
            </div>
            <div className="flex items-center gap-3">
              {journey.status !== "CANCELLED" && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setShowTravelEdit((v) => !v)}
                  className="text-[#4A463F] hover:text-[#191817] underline"
                >
                  {showTravelEdit ? "Close" : "Configure Origin & Refresh"}
                </button>
              )}
              {journey.maps_url && (
                <a
                  href={journey.maps_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-[#C85A32] font-semibold hover:underline"
                >
                  Open Apple Maps Route →
                </a>
              )}
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-[11px] text-[#4A463F]">
            <div>
              <span className="font-medium text-[#191817]">Origin:</span>{" "}
              {journey.origin_label || "Not configured (destination-only route)"}
            </div>
            <div>
              <span className="font-medium text-[#191817]">Destination:</span>{" "}
              {journey.venue_address || journey.venue_name}
            </div>
            <div>
              <span className="font-medium text-[#191817]">Mode & Buffer:</span>{" "}
              {journey.travel_mode} · {journey.arrival_buffer_min}m arrival buffer
            </div>
            <div>
              <span className="font-medium text-[#191817]">Road Distance & Duration:</span>{" "}
              {journey.road_distance_km != null ? `${journey.road_distance_km} km` : "Unavailable"}
              {journey.travel_duration_min != null ? ` · ${journey.travel_duration_min} min` : ""}
              {journey.traffic_duration_min != null
                ? ` (${journey.traffic_duration_min} min w/ traffic)`
                : journey.travel_provider === "osrm" && journey.travel_duration_min != null
                ? " (traffic unsupported by OSRM)"
                : ""}
            </div>
            <div>
              <span className="font-medium text-[#191817]">Recommended Arrival:</span>{" "}
              {journey.recommended_arrival_iso
                ? new Date(journey.recommended_arrival_iso).toLocaleString()
                : "Unavailable"}
            </div>
            <div>
              <span className="font-medium text-[#191817]">Recommended Departure:</span>{" "}
              {journey.departure_iso
                ? new Date(journey.departure_iso).toLocaleString()
                : "Unavailable (requires live route)"}
            </div>
          </div>

          {(journey.travel_provider || journey.travel_calculated_at || journey.travel_failure_reason) && (
            <div className="text-[10px] text-[#6B655B] flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-[#E8E5DC]">
              <span>
                Provider: {journey.travel_provider || "None"}
                {journey.travel_calculated_at
                  ? ` · Calculated ${new Date(journey.travel_calculated_at).toLocaleString()}`
                  : ""}
              </span>
              {journey.travel_failure_reason && (
                <span className="text-amber-800">{journey.travel_failure_reason}</span>
              )}
            </div>
          )}

          {showTravelEdit && journey.status !== "CANCELLED" && (
            <div className="pt-2 border-t border-[#E8E5DC] space-y-2">
              {origins.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] font-medium text-[#191817]">Saved Origins:</span>
                  {origins.map((orig: any) => (
                    <button
                      key={orig.id}
                      type="button"
                      disabled={busy}
                      onClick={() => handleRefreshTravel(orig.id)}
                      className="px-2 py-1 rounded border border-[#D6CFC2] bg-white hover:bg-[#F4F2EC] text-[11px]"
                    >
                      {orig.label} ({orig.origin_type})
                    </button>
                  ))}
                </div>
              )}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <input
                  type="text"
                  value={originInput}
                  onChange={(e) => setOriginInput(e.target.value)}
                  placeholder="Starting address (explicitly entered)"
                  className="sm:col-span-2 px-2.5 py-1.5 rounded-lg border border-[#D6CFC2] bg-white text-[11px]"
                />
                <div className="flex gap-1.5">
                  <select
                    value={modeInput}
                    onChange={(e) => setModeInput(e.target.value)}
                    className="px-2 py-1.5 rounded-lg border border-[#D6CFC2] bg-white text-[11px]"
                  >
                    <option value="driving">Driving</option>
                    <option value="walking">Walking</option>
                    <option value="transit">Transit</option>
                  </select>
                  <select
                    value={bufferInput}
                    onChange={(e) => setBufferInput(Number(e.target.value))}
                    className="px-2 py-1.5 rounded-lg border border-[#D6CFC2] bg-white text-[11px]"
                  >
                    <option value={15}>15m</option>
                    <option value={30}>30m</option>
                    <option value={45}>45m</option>
                    <option value={60}>60m</option>
                  </select>
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label className="flex items-center gap-1.5 text-[11px] text-[#4A463F]">
                  <input
                    type="checkbox"
                    checked={saveOriginConsent}
                    onChange={(e) => setSaveOriginConsent(e.target.checked)}
                  />
                  I consent to save this starting address for my travel estimates
                </label>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => handleRefreshTravel()}
                  className="px-3 py-1.5 rounded-lg bg-[#191817] hover:bg-[#C85A32] text-white font-semibold text-[11px] disabled:opacity-40"
                >
                  Refresh Travel Estimate
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Proposed / Executed Actions */}
      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="font-bold uppercase tracking-wider text-[11px] text-[#6B655B]">
            Coordinated Application Actions ({actions.length})
          </div>
          {execMetrics && (
            <span className="text-[10px] font-mono text-[#6B655B]">
              {execMetrics.parallel_waves} wave(s) · max {execMetrics.max_parallel_tasks} parallel · {execMetrics.end_to_end_duration_ms}ms
            </span>
          )}
        </div>
        <div className="divide-y divide-[#E8E5DC] rounded-xl border border-[#E8E5DC] bg-[#FAF8F4]/50">
          {actions.map((act: any) => {
            const isChecked = selectedIds.includes(act.id);
            const canToggle = act.status === "PENDING_APPROVAL";
            return (
              <div key={act.id} className="p-3 flex items-start justify-between gap-3">
                <div className="flex items-start gap-2.5">
                  {showCustomise && canToggle && (
                    <input
                      type="checkbox"
                      checked={isChecked}
                      onChange={() =>
                        setSelectedIds((prev) =>
                          prev.includes(act.id)
                            ? prev.filter((id) => id !== act.id)
                            : [...prev, act.id]
                        )
                      }
                      className="mt-0.5"
                    />
                  )}
                  <div>
                    <div className="font-semibold text-[#191817]">
                      {APP_LABEL[act.target_app] || act.target_app} — {act.title}
                    </div>
                    <div className="text-[#6B655B] mt-0.5">{act.preview_summary}</div>
                    {act.target_app === "gmail" && act.payload_json && (
                      <div className="mt-1.5 rounded-lg bg-white border border-[#E8E5DC] p-2 space-y-0.5 text-[11px] text-[#4A463F]">
                        <div>
                          <span className="font-medium text-[#191817]">To:</span>{" "}
                          {act.payload_json.to_email || "(missing recipient)"}
                        </div>
                        <div>
                          <span className="font-medium text-[#191817]">Subject:</span>{" "}
                          {act.payload_json.subject}
                        </div>
                        {act.payload_json.body && (
                          <div className="text-[#6B655B] line-clamp-2 whitespace-pre-line">
                            {act.payload_json.body}
                          </div>
                        )}
                      </div>
                    )}
                    <div className="flex flex-wrap gap-1.5 mt-1 text-[10px]">
                      {act.specialist_agent && (
                        <span className="px-1.5 py-0.5 rounded bg-slate-100 border border-slate-200 text-slate-700 font-mono">
                          Agent: {act.specialist_agent}
                        </span>
                      )}
                      {Array.isArray(act.dependencies) && act.dependencies.length > 0 && (
                        <span className="px-1.5 py-0.5 rounded bg-purple-50 border border-purple-200 text-purple-800">
                          Depends on: {act.dependencies.map((d: string) => d.split(":").slice(1).join(":")).join(", ")}
                        </span>
                      )}
                      {Number(act.retry_count || 0) > 0 && (
                        <span className="px-1.5 py-0.5 rounded bg-yellow-50 border border-yellow-200 text-yellow-800">
                          Retries: {act.retry_count}/{act.max_retries ?? 3}
                        </span>
                      )}
                      {act.last_attempt_at && (
                        <span className="px-1.5 py-0.5 rounded bg-white border border-[#E8E5DC] text-[#6B655B]">
                          Last run: {new Date(act.last_attempt_at).toLocaleTimeString()}
                        </span>
                      )}
                      {act.requires_os_permission && (
                        <span className="px-1.5 py-0.5 rounded bg-amber-50 border border-amber-200 text-amber-800">
                          OS Permission Required
                        </span>
                      )}
                      {act.requires_external_email && (
                        <span className="px-1.5 py-0.5 rounded bg-blue-50 border border-blue-200 text-blue-800">
                          External Email
                        </span>
                      )}
                      {act.requires_location && (
                        <span className="px-1.5 py-0.5 rounded bg-emerald-50 border border-emerald-200 text-emerald-800">
                          Uses Authorised Location
                        </span>
                      )}
                      {(act.external_object_id || act.provider_message_id) && (
                        <span className="px-1.5 py-0.5 rounded bg-white border border-[#D6CFC2] font-mono text-[#4A463F]">
                          {act.target_app === "gmail"
                            ? `Accepted by Gmail: ${act.provider_message_id || act.external_object_id}`
                            : `ID: ${act.external_object_id}`}
                        </span>
                      )}
                    </div>
                    {act.status === "UNKNOWN_OUTCOME" && (
                      <div className="text-amber-800 mt-1 text-[11px]">
                        Uncertain send outcome after timeout; automatic resend is blocked to avoid duplicate email.
                      </div>
                    )}
                    {act.error_message && (
                      <div className="text-red-700 mt-1 text-[11px]">{act.error_message}</div>
                    )}
                  </div>
                </div>
                <span
                  className={`px-2 py-0.5 rounded-full border text-[10px] font-semibold shrink-0 ${
                    STATUS_BADGE[act.status] || "bg-slate-100 text-slate-700 border-slate-200"
                  }`}
                >
                  {formatActionStatusLabel(act)}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      {/* Consolidated Approval & Recovery Controls */}
      <div className="flex flex-wrap items-center gap-2">
        {hasPendingApproval && journey.status !== "CANCELLED" && (
          <>
            <button
              type="button"
              disabled={busy}
              data-testid="journey-approve-all-btn"
              onClick={() => handleDecision("approved_all")}
              className="px-4 py-2 rounded-lg bg-[#191817] hover:bg-[#C85A32] text-white font-semibold disabled:opacity-40"
            >
              Approve All & Execute
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                if (showCustomise) {
                  handleDecision("approved_selected");
                } else {
                  setShowCustomise(true);
                }
              }}
              className="px-3 py-2 rounded-lg border border-[#D6CFC2] bg-white hover:bg-[#F4F2EC] font-medium"
            >
              {showCustomise ? `Approve Selected (${selectedIds.length})` : "Customise Selected"}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => handleDecision("deferred")}
              className="px-3 py-2 rounded-lg text-[#6B655B] hover:text-[#191817]"
            >
              Not Now
            </button>
          </>
        )}

        {hasRetryable && journey.status !== "CANCELLED" && (
          <button
            type="button"
            disabled={busy}
            data-testid="journey-retry-btn"
            onClick={handleRetry}
            className="px-3.5 py-2 rounded-lg bg-[#C85A32] hover:bg-[#B24D28] text-white font-semibold disabled:opacity-40"
          >
            Retry Pending / Failed Actions
          </button>
        )}

        {journey.status !== "CANCELLED" && !hasPendingApproval && (
          <button
            type="button"
            disabled={busy}
            onClick={handleRevoke}
            className="px-3 py-1.5 rounded-lg border border-red-200 text-red-700 hover:bg-red-50 ml-auto"
          >
            Revoke Consent
          </button>
        )}
      </div>

      {/* Audit Timeline */}
      {!compact && audit_logs.length > 0 && (
        <div className="space-y-1.5 pt-2 border-t border-[#E8E5DC]">
          <div className="font-bold uppercase tracking-wider text-[11px] text-[#6B655B]">
            Coordination Audit Timeline
          </div>
          <ul className="space-y-1 text-[11px] text-[#4A463F]">
            {audit_logs.map((log: any) => (
              <li key={log.id} className="flex items-start justify-between gap-2">
                <span>
                  <span className="font-mono text-[#8E897F]">[{log.actor}]</span> {log.message}
                </span>
                <span className="text-[#8E897F] shrink-0">
                  {log.created_at ? new Date(log.created_at).toLocaleTimeString() : ""}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
