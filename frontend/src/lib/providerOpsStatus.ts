export interface ProviderOpsBadgeMeta {
  label: string;
  kind: "recommendation" | "pending_approval" | "confirmed" | "verified" | "warning" | "cancelled";
  badgeClass: string;
}

export function getBookingRequestBadgeMeta(status: string): ProviderOpsBadgeMeta {
  switch ((status || "").toUpperCase()) {
    case "PROVISIONAL":
      return {
        label: "Provisional Hold",
        kind: "pending_approval",
        badgeClass: "bg-amber-50 text-amber-800 border-amber-200",
      };
    case "AWAITING_PROVIDER_APPROVAL":
      return {
        label: "Awaiting Provider Approval",
        kind: "pending_approval",
        badgeClass: "bg-orange-50 text-orange-800 border-orange-200",
      };
    case "CONFIRMED":
      return {
        label: "Confirmed Booking",
        kind: "confirmed",
        badgeClass: "bg-emerald-50 text-emerald-800 border-emerald-200",
      };
    case "CANCELLED":
    case "REJECTED":
      return {
        label: status === "REJECTED" ? "Rejected" : "Cancelled",
        kind: "cancelled",
        badgeClass: "bg-stone-100 text-stone-700 border-stone-300",
      };
    default:
      return {
        label: "Booking Request",
        kind: "recommendation",
        badgeClass: "bg-sky-50 text-sky-800 border-sky-200",
      };
  }
}

export function getComplianceBadgeMeta(status: string): ProviderOpsBadgeMeta {
  switch ((status || "").toUpperCase()) {
    case "VERIFIED":
      return {
        label: "Verified",
        kind: "verified",
        badgeClass: "bg-emerald-50 text-emerald-800 border-emerald-200",
      };
    case "EXPIRED":
      return {
        label: "Expired",
        kind: "warning",
        badgeClass: "bg-rose-50 text-rose-800 border-rose-200",
      };
    default:
      return {
        label: "Unverified (Needs Verification)",
        kind: "warning",
        badgeClass: "bg-amber-50 text-amber-800 border-amber-200",
      };
  }
}
