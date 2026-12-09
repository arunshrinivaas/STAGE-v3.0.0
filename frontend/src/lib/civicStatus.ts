export interface CivicStatusMeta {
  label: string;
  stageKind:
    | "ai_recommendation"
    | "draft_prepared"
    | "awaiting_approval"
    | "submitted"
    | "acknowledged"
    | "approved"
    | "manual_action_required"
    | "terminal_negative";
  badgeClass: string;
}

const STATUS_MAP: Record<string, CivicStatusMeta> = {
  DISCOVERED: {
    label: "AI Recommendation",
    stageKind: "ai_recommendation",
    badgeClass: "bg-[#F4F2EC] text-[#5A554D] border-[#E8E5DC]",
  },
  ASSESSING: {
    label: "AI Assessing",
    stageKind: "ai_recommendation",
    badgeClass: "bg-[#F4F2EC] text-[#5A554D] border-[#E8E5DC]",
  },
  NEEDS_VERIFICATION: {
    label: "Needs Verification",
    stageKind: "ai_recommendation",
    badgeClass: "bg-amber-50 text-amber-800 border-amber-200",
  },
  NEEDS_INFORMATION: {
    label: "Needs Information",
    stageKind: "ai_recommendation",
    badgeClass: "bg-amber-50 text-amber-800 border-amber-200",
  },
  INFORMATION_REQUIRED: {
    label: "Information Required",
    stageKind: "ai_recommendation",
    badgeClass: "bg-amber-50 text-amber-800 border-amber-200",
  },
  READY_FOR_REVIEW: {
    label: "AI Recommendation Ready",
    stageKind: "ai_recommendation",
    badgeClass: "bg-sky-50 text-sky-800 border-sky-200",
  },
  PREPARED: {
    label: "Draft Prepared",
    stageKind: "draft_prepared",
    badgeClass: "bg-indigo-50 text-indigo-800 border-indigo-200",
  },
  AWAITING_APPROVAL: {
    label: "Awaiting Organiser Approval",
    stageKind: "awaiting_approval",
    badgeClass: "bg-orange-50 text-orange-800 border-orange-200",
  },
  AWAITING_ORGANISER_APPROVAL: {
    label: "Awaiting Organiser Approval",
    stageKind: "awaiting_approval",
    badgeClass: "bg-orange-50 text-orange-800 border-orange-200",
  },
  APPROVED_FOR_SUBMISSION: {
    label: "Approved for Submission",
    stageKind: "awaiting_approval",
    badgeClass: "bg-teal-50 text-teal-800 border-teal-200",
  },
  SUBMISSION_PENDING: {
    label: "Submission Pending",
    stageKind: "submitted",
    badgeClass: "bg-blue-50 text-blue-800 border-blue-200",
  },
  SUBMITTED: {
    label: "Submitted",
    stageKind: "submitted",
    badgeClass: "bg-blue-50 text-blue-800 border-blue-200",
  },
  ACKNOWLEDGED: {
    label: "Authority Acknowledged",
    stageKind: "acknowledged",
    badgeClass: "bg-cyan-50 text-cyan-800 border-cyan-200",
  },
  UNDER_REVIEW: {
    label: "Under Authority Review",
    stageKind: "acknowledged",
    badgeClass: "bg-cyan-50 text-cyan-800 border-cyan-200",
  },
  APPROVED: {
    label: "Approved (Verified)",
    stageKind: "approved",
    badgeClass: "bg-emerald-50 text-emerald-800 border-emerald-200",
  },
  MANUAL_ACTION_REQUIRED: {
    label: "Manual Action Required",
    stageKind: "manual_action_required",
    badgeClass: "bg-rose-50 text-rose-800 border-rose-200",
  },
  CLARIFICATION_REQUIRED: {
    label: "Clarification Required",
    stageKind: "manual_action_required",
    badgeClass: "bg-rose-50 text-rose-800 border-rose-200",
  },
  ADDITIONAL_INFORMATION_REQUIRED: {
    label: "Additional Info Required",
    stageKind: "manual_action_required",
    badgeClass: "bg-rose-50 text-rose-800 border-rose-200",
  },
  REJECTED: {
    label: "Rejected",
    stageKind: "terminal_negative",
    badgeClass: "bg-red-50 text-red-800 border-red-200",
  },
  EXPIRED: {
    label: "Expired",
    stageKind: "terminal_negative",
    badgeClass: "bg-stone-100 text-stone-700 border-stone-300",
  },
  WITHDRAWN: {
    label: "Withdrawn",
    stageKind: "terminal_negative",
    badgeClass: "bg-stone-100 text-stone-700 border-stone-300",
  },
  CANCELLED: {
    label: "Cancelled",
    stageKind: "terminal_negative",
    badgeClass: "bg-stone-100 text-stone-700 border-stone-300",
  },
};

export function getCivicStatusMeta(status: string): CivicStatusMeta {
  const key = (status || "").toUpperCase();
  return (
    STATUS_MAP[key] || {
      label: status || "Unknown",
      stageKind: "ai_recommendation",
      badgeClass: "bg-[#F4F2EC] text-[#5A554D] border-[#E8E5DC]",
    }
  );
}
