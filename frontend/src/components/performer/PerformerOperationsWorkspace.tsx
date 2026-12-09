"use client";

import React, { useEffect, useState } from "react";
import { api } from "@/services/api";
import { getPerformerApplicationBadgeMeta } from "@/lib/performerOpsStatus";

export function PerformerOperationsWorkspace() {
  const [profile, setProfile] = useState<Record<string, any> | null>(null);
  const [portfolio, setPortfolio] = useState<any[]>([]);
  const [matches, setMatches] = useState<any[]>([]);
  const [workflows, setWorkflows] = useState<any[]>([]);
  const [calendar, setCalendar] = useState<any[]>([]);
  const [earnings, setEarnings] = useState<Record<string, any> | null>(null);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  // Profile & Autonomy state
  const [stageName, setStageName] = useState("");
  const [genresText, setGenresText] = useState("");
  const [city, setCity] = useState("");
  const [monitoringEnabled, setMonitoringEnabled] = useState(true);
  const [autoSubmitModel2, setAutoSubmitModel2] = useState(false);

  // Portfolio & Approval state
  const [assetTitle, setAssetTitle] = useState("");
  const [assetType, setAssetType] = useState("recording");
  const [assetUrl, setAssetUrl] = useState("");
  const [approvalId, setApprovalId] = useState("");

  const loadAll = async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [profRes, portRes, wfRes, calRes, earnRes] = await Promise.all([
        api.getPerformerOpsProfile(),
        api.listPerformerPortfolio(),
        api.listPerformerApplicationWorkflows(),
        api.listPerformerCalendar(),
        api.getPerformerEarnings(),
      ]);
      const op = profRes.operations_profile;
      setProfile(op);
      if (op) {
        setStageName(op.stage_name || "");
        setGenresText((op.genres_json || []).join(", "));
        setCity(op.city || "");
        setMonitoringEnabled(op.monitoring_enabled ?? true);
        setAutoSubmitModel2(Boolean(op.autonomy_policy_json?.auto_submit_predefined_model2));
      }
      setPortfolio(portRes);
      setWorkflows(wfRes);
      setCalendar(calRes);
      setEarnings(earnRes);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to load performer operations workspace.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const saved = await api.upsertPerformerOpsProfile({
        stage_name: stageName || undefined,
        genres_json: genresText
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
        city: city || undefined,
        monitoring_enabled: monitoringEnabled,
        autonomy_policy_json: {
          auto_submit_predefined_model2: autoSubmitModel2,
          require_compensation_approval: true,
        },
      });
      setProfile(saved);
      setNoticeMsg("Saved performer career profile & autonomy policy.");
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to save performer profile.");
    }
  };

  const handleDiscover = async () => {
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const res = await api.discoverPerformerOpportunities(true);
      setMatches(res.matches || []);
      setNoticeMsg(
        `Evaluated ${res.total_evaluated} opportunities (${res.new_opportunities} new).`
      );
    } catch (err: any) {
      setErrorMsg(err?.message || "Discovery failed.");
    }
  };

  const handleAddAsset = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!assetTitle.trim()) return;
    setErrorMsg(null);
    try {
      await api.addPerformerPortfolioAsset({
        asset_type: assetType,
        title: assetTitle.trim(),
        url_or_ref: assetUrl.trim() || undefined,
      });
      setAssetTitle("");
      setAssetUrl("");
      await loadAll();
      setNoticeMsg("Added portfolio asset.");
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to add portfolio asset.");
    }
  };

  return (
    <div className="space-y-6 animate-in fade-in duration-200">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="font-editorial text-xl sm:text-2xl font-medium text-[#191817]">
            Autonomous Performer Operations
          </h2>
          <p className="text-xs text-[#6B665E]">
            Career profile, portfolio assets, deterministic opportunity matching, approval-gated Model 2 applications, calendar, and Model 1/2/3 earnings.
          </p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={handleDiscover}
            className="px-4 py-2 rounded-full bg-[#C85A32] text-white text-xs font-medium hover:bg-[#B34D28]"
          >
            Discover Opportunities
          </button>
          <button
            type="button"
            onClick={loadAll}
            className="px-4 py-2 rounded-full border border-[#E8E5DC] text-xs font-medium hover:bg-[#F4F2EC]"
          >
            {loading ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </div>

      {errorMsg && <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-800">{errorMsg}</div>}
      {noticeMsg && <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-xs text-emerald-800">{noticeMsg}</div>}

      {/* Career Profile & Autonomy Policy */}
      <form onSubmit={handleSaveProfile} className="p-5 bg-white rounded-2xl border border-[#E8E5DC] space-y-4">
        <div className="text-sm font-semibold text-[#191817]">
          Career Profile & Autonomy Preferences {profile ? "" : "(Not yet configured)"}
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
          <input
            type="text"
            value={stageName}
            onChange={(e) => setStageName(e.target.value)}
            placeholder="Stage / Artist Name"
            className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
          />
          <input
            type="text"
            value={genresText}
            onChange={(e) => setGenresText(e.target.value)}
            placeholder="Genres (comma-separated, e.g. Classical, Folk)"
            className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
          />
          <input
            type="text"
            value={city}
            onChange={(e) => setCity(e.target.value)}
            placeholder="Base City (e.g. Chennai)"
            className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
          />
        </div>
        <div className="flex flex-wrap items-center gap-4 text-xs text-[#5A554D]">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={monitoringEnabled} onChange={(e) => setMonitoringEnabled(e.target.checked)} />
            <span>Enable Opportunity Monitoring</span>
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={autoSubmitModel2} onChange={(e) => setAutoSubmitModel2(e.target.checked)} />
            <span>Auto-submit predefined Model 2 opportunities (otherwise approval required)</span>
          </label>
          <button type="submit" className="ml-auto px-4 py-2 rounded-full bg-[#191817] text-white font-medium hover:bg-[#333]">
            Save Career Profile
          </button>
        </div>
      </form>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Opportunity Matches */}
        <div className="p-5 bg-white rounded-2xl border border-[#E8E5DC] space-y-3">
          <div className="text-sm font-semibold text-[#191817]">
            Discovered Opportunities ({matches.length})
          </div>
          {matches.length === 0 ? (
            <div className="text-xs text-[#6B665E]">Click &ldquo;Discover Opportunities&rdquo; to run deterministic matching.</div>
          ) : (
            <div className="space-y-2">
              {matches.map((item) => (
                <div key={item.match.id} className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC] text-xs space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-[#191817]">{item.event_title}</span>
                    <span className="px-2 py-0.5 rounded-full bg-white border border-[#E8E5DC] text-[10px]">
                      Score {item.match.match_score} · {item.is_new ? "NEW" : "Reviewed"}
                    </span>
                  </div>
                  <div className="text-[11px] text-[#6B665E]">
                    {item.city} · {item.event_date} · {item.match.eligible ? "Eligible" : "Needs Review"}
                  </div>
                  <button
                    type="button"
                    onClick={async () => {
                      await api.preparePerformerApplication({ event_id: item.match.event_id });
                      await loadAll();
                      setNoticeMsg(`Prepared application draft for ${item.event_title}.`);
                    }}
                    className="px-3 py-1 rounded-full bg-[#191817] text-white text-[11px]"
                  >
                    Prepare Application Draft
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Application Workflows */}
        <div className="p-5 bg-white rounded-2xl border border-[#E8E5DC] space-y-3">
          <div className="text-sm font-semibold text-[#191817]">
            Application Workflows ({workflows.length})
          </div>
          <input
            type="text"
            value={approvalId}
            onChange={(e) => setApprovalId(e.target.value)}
            placeholder="Performer Approval ID (required unless auto-submit enabled)"
            className="w-full px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6] text-xs"
          />
          {workflows.length === 0 ? (
            <div className="text-xs text-[#6B665E]">No application drafts yet.</div>
          ) : (
            <div className="space-y-2">
              {workflows.map((wf) => {
                const meta = getPerformerApplicationBadgeMeta(wf.status);
                return (
                  <div key={wf.id} className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC] text-xs space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-[#191817]">Event {wf.event_id}</span>
                      <span className={`px-2 py-0.5 rounded-full text-[10px] font-medium border ${meta.badgeClass}`}>
                        {meta.label}
                      </span>
                    </div>
                    {wf.last_status_note && <div className="text-[11px] text-[#5A554D]">{wf.last_status_note}</div>}
                    {wf.status !== "SUBMITTED" && wf.status !== "ACCEPTED" && (
                      <button
                        type="button"
                        onClick={async () => {
                          try {
                            await api.submitPerformerApplicationWorkflow(wf.id, approvalId || undefined);
                            await loadAll();
                            setNoticeMsg(`Submitted application ${wf.id}.`);
                          } catch (err: any) {
                            setErrorMsg(err?.message || "Submission requires approval.");
                          }
                        }}
                        className="px-3 py-1 rounded-full bg-[#C85A32] text-white text-[11px]"
                      >
                        Submit Authorised Application
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Portfolio Assets */}
        <div className="p-5 bg-white rounded-2xl border border-[#E8E5DC] space-y-3">
          <div className="text-sm font-semibold text-[#191817]">Portfolio & Riders ({portfolio.length})</div>
          <form onSubmit={handleAddAsset} className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
            <select
              value={assetType}
              onChange={(e) => setAssetType(e.target.value)}
              className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
            >
              <option value="recording">Recording</option>
              <option value="technical_rider">Technical Rider</option>
              <option value="bio">Biography</option>
              <option value="certification">Certification</option>
            </select>
            <input
              type="text"
              value={assetTitle}
              onChange={(e) => setAssetTitle(e.target.value)}
              placeholder="Asset title"
              className="px-3 py-2 rounded-xl border border-[#E8E5DC] bg-[#FAF9F6]"
            />
            <button type="submit" className="px-3 py-2 rounded-full bg-[#191817] text-white font-medium">
              Add Asset
            </button>
          </form>
          {portfolio.map((a) => (
            <div key={a.id} className="p-2.5 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC] text-xs flex justify-between">
              <span className="font-medium text-[#191817]">{a.title}</span>
              <span className="text-[11px] text-[#6B665E]">{a.asset_type} · v{a.version}</span>
            </div>
          ))}
        </div>

        {/* Calendar & Earnings */}
        <div className="p-5 bg-white rounded-2xl border border-[#E8E5DC] space-y-4">
          <div className="text-sm font-semibold text-[#191817]">
            Calendar Commitments ({calendar.length}) & Deterministic Earnings
          </div>
          {earnings && (
            <div className="grid grid-cols-2 gap-2 text-xs">
              <div className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC]">
                <div className="text-[11px] text-[#6B665E]">Performer Earnings (Model 1 15%)</div>
                <div className="text-sm font-semibold text-[#191817]">${earnings.total_performer_earnings}</div>
              </div>
              <div className="p-3 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC]">
                <div className="text-[11px] text-[#6B665E]">Cause Impact Generated</div>
                <div className="text-sm font-semibold text-[#191817]">${earnings.total_cause_impact}</div>
              </div>
            </div>
          )}
          {calendar.map((c) => (
            <div key={c.id} className="p-2.5 rounded-xl bg-[#FAF9F6] border border-[#E8E5DC] text-xs">
              <div className="font-medium text-[#191817]">{c.title} ({c.commitment_type})</div>
              <div className="text-[11px] text-[#6B665E]">{c.start_utc} → {c.end_utc}</div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
