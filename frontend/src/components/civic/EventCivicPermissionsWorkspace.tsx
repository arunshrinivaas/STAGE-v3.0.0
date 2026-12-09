"use client";

import React, { useEffect, useState } from "react";
import { api } from "@/services/api";
import {
  CivicAuthority,
  CivicPermissionCase,
  MunicipalIntimationDocument,
  PerformanceEvent,
} from "@/types";
import { getCivicStatusMeta } from "@/lib/civicStatus";

interface Props {
  events: PerformanceEvent[];
}

export function EventCivicPermissionsWorkspace({ events }: Props) {
  const [cases, setCases] = useState<CivicPermissionCase[]>([]);
  const [authorities, setAuthorities] = useState<CivicAuthority[]>([]);
  const [selectedCase, setSelectedCase] = useState<CivicPermissionCase | null>(null);
  const [caseDocs, setCaseDocs] = useState<MunicipalIntimationDocument[]>([]);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  // Create / assess form state
  const [selectedEventId, setSelectedEventId] = useState<string>(events[0]?.id || "");
  const [city, setCity] = useState<string>("");
  const [venueType, setVenueType] = useState<string>("Auditorium");
  const [indoorOutdoor, setIndoorOutdoor] = useState<string>("indoor");
  const [usesAmplifiedSound, setUsesAmplifiedSound] = useState<boolean>(true);
  const [hasTemporaryStructures, setHasTemporaryStructures] = useState<boolean>(false);
  const [hasFoodOrFundraising, setHasFoodOrFundraising] = useState<boolean>(false);

  // Document & submission & reminder state
  const [signatoryName, setSignatoryName] = useState("");
  const [venueAddress, setVenueAddress] = useState("");
  const [submitChannel, setSubmitChannel] = useState("manual");
  const [approvalId, setApprovalId] = useState("");
  const [reminderTitle, setReminderTitle] = useState("Follow up with civic authority");
  const [reminderDate, setReminderDate] = useState("");

  const loadCasesAndAuthorities = async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [loadedCases, loadedAuthorities] = await Promise.all([
        api.listCivicCases(),
        api.listCivicAuthorities(),
      ]);
      setCases(loadedCases);
      setAuthorities(loadedAuthorities);
      if (loadedCases.length > 0 && !selectedCase) {
        setSelectedCase(loadedCases[0]);
      }
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to load civic permission cases.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadCasesAndAuthorities();
  }, []);

  useEffect(() => {
    if (!selectedCase) {
      setCaseDocs([]);
      return;
    }
    api
      .listCivicDocuments(selectedCase.id)
      .then(setCaseDocs)
      .catch(() => setCaseDocs([]));
  }, [selectedCase?.id]);

  const handleCreateCase = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const created = await api.createCivicCase({
        eventId: selectedEventId || undefined,
        city: city || undefined,
        venueType,
        indoorOutdoor,
        usesAmplifiedSound,
        hasTemporaryStructures,
        hasFoodOrFundraising,
      });
      setCases((prev) => [created, ...prev]);
      setSelectedCase(created);
      setNoticeMsg(`Created civic permission case ${created.id} (${created.status}).`);
    } catch (err: any) {
      setErrorMsg(err?.message || "Could not create civic permission case.");
    }
  };

  const handlePrepareDocument = async () => {
    if (!selectedCase) return;
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const res = await api.prepareCivicDocument(selectedCase.id, {
        applicationData: {
          organiser_contact_name: signatoryName || undefined,
          venue_address: venueAddress || undefined,
        },
      });
      setSelectedCase(res.case);
      setCases((prev) => prev.map((c) => (c.id === res.case.id ? res.case : c)));
      setCaseDocs((prev) => [res.document, ...prev]);
      setNoticeMsg(`Prepared application draft '${res.document.title}' (${res.case.status}).`);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to prepare application document.");
    }
  };

  const handleSubmitCase = async () => {
    if (!selectedCase) return;
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const res = await api.submitCivicCase(selectedCase.id, {
        channel: submitChannel,
        approvalId: approvalId || undefined,
      });
      setSelectedCase(res.case);
      setCases((prev) => prev.map((c) => (c.id === res.case.id ? res.case : c)));
      setNoticeMsg(String(res.submission_result?.note || `Case updated to ${res.case.status}.`));
    } catch (err: any) {
      setErrorMsg(err?.message || "Submission blocked or failed.");
    }
  };

  const handleScheduleReminder = async () => {
    if (!selectedCase || !reminderDate) return;
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const res = await api.scheduleCivicReminder(selectedCase.id, {
        title: reminderTitle,
        targetDate: reminderDate,
        targetTime: "09:00",
      });
      setSelectedCase(res.case);
      setNoticeMsg(`Scheduled reminder in your timezone (${res.timezone}) for ${res.local_iso}.`);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to schedule reminder.");
    }
  };

  return (
    <div className="space-y-6 animate-in fade-in duration-200">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="font-editorial text-xl sm:text-2xl font-medium text-[#191817]">
            Autonomous Civic Permission Lifecycle
          </h2>
          <p className="text-xs text-[#6B665E]">
            Grounded requirement discovery, authority verification, draft application preparation, and approval-gated submission.
          </p>
        </div>
        <button
          onClick={loadCasesAndAuthorities}
          className="px-4 py-2 rounded-full border border-[#E8E5DC] text-xs font-medium text-[#191817] hover:bg-[#F4F2EC]"
        >
          {loading ? "Refreshing..." : "Refresh Cases"}
        </button>
      </div>

      {errorMsg && (
        <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-800">
          {errorMsg}
        </div>
      )}
      {noticeMsg && (
        <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-xs text-emerald-800">
          {noticeMsg}
        </div>
      )}

      {/* Assess & Create Case Form */}
      <form onSubmit={handleCreateCase} className="p-5 bg-white rounded-2xl border border-[#E8E5DC] space-y-4">
        <div className="text-sm font-semibold text-[#191817]">Run Grounded Civic Permission Assessment</div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
          <select
            value={selectedEventId}
            onChange={(e) => {
              setSelectedEventId(e.target.value);
              const matched = events.find((ev) => ev.id === e.target.value);
              if (matched?.location?.venueName) setVenueType(matched.location.venueName);
            }}
            className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
          >
            <option value="">Standalone Assessment (No Event)</option>
            {events.map((ev) => (
              <option key={ev.id} value={ev.id}>
                {ev.title} ({ev.location?.venueName || "Venue"})
              </option>
            ))}
          </select>
          <input
            type="text"
            value={city}
            onChange={(e) => setCity(e.target.value)}
            placeholder="City / Municipality (e.g. Bengaluru)"
            className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
          />
          <input
            type="text"
            value={venueType}
            onChange={(e) => setVenueType(e.target.value)}
            placeholder="Venue Type (e.g. Open Park, Auditorium)"
            className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
          />
          <select
            value={indoorOutdoor}
            onChange={(e) => setIndoorOutdoor(e.target.value)}
            className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
          >
            <option value="indoor">Indoor</option>
            <option value="outdoor">Outdoor</option>
            <option value="hybrid">Hybrid</option>
          </select>
        </div>
        <div className="flex flex-wrap items-center gap-4 text-xs text-[#5A554D]">
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={usesAmplifiedSound} onChange={(e) => setUsesAmplifiedSound(e.target.checked)} />
            Amplified Sound
          </label>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={hasTemporaryStructures} onChange={(e) => setHasTemporaryStructures(e.target.checked)} />
            Temporary Structures
          </label>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={hasFoodOrFundraising} onChange={(e) => setHasFoodOrFundraising(e.target.checked)} />
            Food / Fundraising
          </label>
          <button
            type="submit"
            className="ml-auto px-4 py-2 rounded-full bg-[#C85A32] text-white font-medium hover:bg-[#B34D28]"
          >
            Assess & Create Case
          </button>
        </div>
      </form>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Case List */}
        <div className="space-y-3">
          <div className="text-xs font-semibold uppercase tracking-wider text-[#6B665E]">
            Permission Cases ({cases.length})
          </div>
          {cases.length === 0 && (
            <div className="p-6 bg-white rounded-2xl border border-dashed border-[#E8E5DC] text-xs text-[#6B665E]">
              No civic permission cases yet. Run an assessment above to start.
            </div>
          )}
          {cases.map((c) => {
            const meta = getCivicStatusMeta(c.status);
            const active = selectedCase?.id === c.id;
            return (
              <button
                key={c.id}
                onClick={() => setSelectedCase(c)}
                className={`w-full text-left p-4 rounded-2xl border transition-all space-y-2 ${
                  active ? "bg-white border-[#C85A32] shadow-xs" : "bg-white border-[#E8E5DC] hover:border-[#C85A32]/50"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-[#191817] truncate">{c.title}</span>
                  <span className={`px-2 py-0.5 rounded-full text-[10px] font-medium border ${meta.badgeClass}`}>
                    {meta.label}
                  </span>
                </div>
                <div className="text-[11px] text-[#6B665E]">
                  {c.city || "Unspecified City"} · {c.authority_name || "Authority Pending Verification"}
                </div>
              </button>
            );
          })}
        </div>

        {/* Selected Case Lifecycle Detail */}
        <div className="lg:col-span-2 space-y-4">
          {selectedCase ? (
            <div className="p-6 bg-white rounded-2xl border border-[#E8E5DC] space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#E8E5DC] pb-4">
                <div>
                  <h3 className="font-editorial text-lg font-medium text-[#191817]">{selectedCase.title}</h3>
                  <p className="text-xs text-[#6B665E]">
                    Case ID: {selectedCase.id} · Authority: {selectedCase.authority_name || "Unverified"}{" "}
                    {selectedCase.submission_reference ? `· Ref: ${selectedCase.submission_reference}` : ""}
                  </p>
                </div>
                <span className={`px-3 py-1 rounded-full text-xs font-medium border ${getCivicStatusMeta(selectedCase.status).badgeClass}`}>
                  {getCivicStatusMeta(selectedCase.status).label} ({selectedCase.status})
                </span>
              </div>

              {selectedCase.last_status_note && (
                <div className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC] text-xs text-[#5A554D]">
                  {selectedCase.last_status_note}
                </div>
              )}

              {/* Requirements & Citations */}
              <div className="space-y-2">
                <div className="text-xs font-semibold text-[#191817]">Requirements & Citations</div>
                {(selectedCase.requirements_json || []).map((req, idx) => (
                  <div key={idx} className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC] text-xs space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-[#191817]">{req.name}</span>
                      <span className="px-2 py-0.5 rounded-full bg-white border border-[#E8E5DC] text-[10px]">
                        {req.applicability_status} · conf {req.confidence}
                      </span>
                    </div>
                    {req.supporting_document && (
                      <div className="text-[11px] text-[#6B665E]">
                        Source: {req.supporting_document} {req.source_date_or_version ? `(${req.source_date_or_version})` : ""}
                      </div>
                    )}
                    {req.source_excerpt && (
                      <div className="text-[11px] text-[#5A554D] italic">{req.source_excerpt}</div>
                    )}
                  </div>
                ))}
              </div>

              {/* Missing Info */}
              {(selectedCase.missing_information_json || []).length > 0 && (
                <div className="p-3 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-900 space-y-1">
                  <div className="font-semibold">Missing Information / Verification Needed</div>
                  <ul className="list-disc pl-4 space-y-0.5">
                    {selectedCase.missing_information_json.map((m, i) => (
                      <li key={i}>{m}</li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Document Preparation */}
              <div className="p-4 rounded-xl border border-[#E8E5DC] space-y-3">
                <div className="text-xs font-semibold text-[#191817]">
                  Application Drafts ({caseDocs.length})
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                  <input
                    type="text"
                    value={signatoryName}
                    onChange={(e) => setSignatoryName(e.target.value)}
                    placeholder="Organiser Signatory Name"
                    className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
                  />
                  <input
                    type="text"
                    value={venueAddress}
                    onChange={(e) => setVenueAddress(e.target.value)}
                    placeholder="Exact Venue Address"
                    className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
                  />
                </div>
                <button
                  type="button"
                  onClick={handlePrepareDocument}
                  className="px-4 py-2 rounded-full bg-[#191817] text-white text-xs font-medium hover:bg-[#333]"
                >
                  Prepare Application Draft
                </button>
                {caseDocs.map((d) => (
                  <div key={d.id} className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC] text-xs space-y-1">
                    <div className="font-medium text-[#191817]">
                      {d.title} ({d.status})
                    </div>
                    <pre className="whitespace-pre-wrap text-[11px] text-[#5A554D] font-mono">
                      {d.renderedText}
                    </pre>
                  </div>
                ))}
              </div>

              {/* Approval-Gated Submission */}
              <div className="p-4 rounded-xl border border-[#E8E5DC] space-y-3">
                <div className="text-xs font-semibold text-[#191817]">
                  Approval-Gated Submission Channel
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
                  <select
                    value={submitChannel}
                    onChange={(e) => setSubmitChannel(e.target.value)}
                    className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
                  >
                    <option value="manual">Manual Filing Package</option>
                    <option value="official_email">Official Email (Gmail OAuth)</option>
                    <option value="verified_portal">Verified Government Portal</option>
                    <option value="official_api">Official Municipal API</option>
                  </select>
                  <input
                    type="text"
                    value={approvalId}
                    onChange={(e) => setApprovalId(e.target.value)}
                    placeholder="Organiser Approval ID (required)"
                    className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
                  />
                  <button
                    type="button"
                    onClick={handleSubmitCase}
                    className="px-4 py-2 rounded-full bg-[#C85A32] text-white font-medium hover:bg-[#B34D28]"
                  >
                    Execute / Prepare Submission
                  </button>
                </div>
              </div>

              {/* Deadline / Follow-Up Reminder */}
              <div className="p-4 rounded-xl border border-[#E8E5DC] space-y-3">
                <div className="text-xs font-semibold text-[#191817]">Follow-Up & Deadline Reminder</div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
                  <input
                    type="text"
                    value={reminderTitle}
                    onChange={(e) => setReminderTitle(e.target.value)}
                    placeholder="Reminder title"
                    className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
                  />
                  <input
                    type="date"
                    value={reminderDate}
                    onChange={(e) => setReminderDate(e.target.value)}
                    className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
                  />
                  <button
                    type="button"
                    onClick={handleScheduleReminder}
                    className="px-4 py-2 rounded-full border border-[#E8E5DC] text-[#191817] font-medium hover:bg-[#F4F2EC]"
                  >
                    Schedule Reminder
                  </button>
                </div>
              </div>
            </div>
          ) : (
            <div className="p-10 bg-white rounded-2xl border border-dashed border-[#E8E5DC] text-center text-xs text-[#6B665E]">
              Select a civic permission case to inspect requirements, drafts, approvals, and submission status.
            </div>
          )}

          {/* Authority Registry */}
          <div className="p-5 bg-white rounded-2xl border border-[#E8E5DC] space-y-3">
            <div className="text-xs font-semibold text-[#191817]">
              Verified Authority Registry ({authorities.length})
            </div>
            {authorities.length === 0 ? (
              <div className="text-xs text-[#6B665E]">
                No authorities persisted in registry yet. STAGE never invents authority emails or portal URLs.
              </div>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                {authorities.map((a) => (
                  <div key={a.id} className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC]">
                    <div className="font-medium text-[#191817]">{a.authority_name}</div>
                    <div className="text-[11px] text-[#6B665E]">
                      {a.jurisdiction} · {a.verification_status}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
