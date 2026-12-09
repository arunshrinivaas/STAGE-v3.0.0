export interface PerformerOpsBadgeMeta {
  label: string;
  stageKind:
    | "recommendation"
    | "draft_prepared"
    | "awaiting_approval"
    | "submitted"
    | "accepted"
    | "confirmed_booking"
    | "terminal_negative";
  badgeClass: string;
}

export function getPerformerApplicationBadgeMeta(status: string): PerformerOpsBadgeMeta {
  switch ((status || "").toUpperCase()) {
    case "DISCOVERED":
    case "ELIGIBILITY_CHECK":
      return {
        label: "Recommendation",
        stageKind: "recommendation",
        badgeClass: "bg-sky-50 text-sky-800 border-sky-200",
      };
    case "NEEDS_INFORMATION":
    case "DRAFT_PREPARED":
      return {
        label: status === "NEEDS_INFORMATION" ? "Needs Information" : "Draft Prepared",
        stageKind: "draft_prepared",
        badgeClass: "bg-indigo-50 text-indigo-800 border-indigo-200",
      };
    case "AWAITING_APPROVAL":
      return {
        label: "Awaiting Performer Approval",
        stageKind: "awaiting_approval",
        badgeClass: "bg-orange-50 text-orange-800 border-orange-200",
      };
    case "SUBMITTED":
    case "UNDER_REVIEW":
    case "SHORTLISTED":
      return {
        label: status === "SHORTLISTED" ? "Shortlisted" : status === "UNDER_REVIEW" ? "Under Review" : "Submitted",
        stageKind: "submitted",
        badgeClass: "bg-blue-50 text-blue-800 border-blue-200",
      };
    case "ACCEPTED":
      return {
        label: "Accepted",
        stageKind: "accepted",
        badgeClass: "bg-teal-50 text-teal-800 border-teal-200",
      };
    case "REJECTED":
    case "WITHDRAWN":
    case "EXPIRED":
      return {
        label: status.charAt(0).toUpperCase() + status.slice(1).toLowerCase(),
        stageKind: "terminal_negative",
        badgeClass: "bg-stone-100 text-stone-700 border-stone-300",
      };
    default:
      return {
        label: status || "Unknown",
        stageKind: "recommendation",
        badgeClass: "bg-[#F4F2EC] text-[#5A554D] border-[#E8E5DC]",
      };
  }
}
