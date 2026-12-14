import {
  StageVenue,
  PerformanceEvent,
  SocialCause,
  CauseChangeHistoryEntry,
  TalentApplication,
  PerformanceRequest,
  AudienceBooking,
  PlatformNotification,
  LedgerEntry,
  AiCommandResponse,
  User,
  RoleType,
  EventChangeHistoryItem,
  EventUpdatePayload,
  VenueUpdatePayload,
  FaqItem,
  HelpAgentResponse,
} from "@/types";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
    this.name = "ApiError";
  }
}

async function request<T>(endpoint: string, options?: RequestInit): Promise<T> {
  const url = `${API_BASE_URL}${endpoint}`;

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };

  // Safely inject Bearer token from localStorage in browser environment
  if (typeof window !== "undefined") {
    try {
      const token = endpoint.startsWith("/api/v3/")
        ? localStorage.getItem("stage_v3_auth_token") || localStorage.getItem("stage_auth_token")
        : localStorage.getItem("stage_auth_token");
      if (token) {
        headers["Authorization"] = `Bearer ${token}`;
      }
    } catch {
      // Ignore localStorage access issues
    }
  }

  const controller = options?.signal ? null : new AbortController();
  const timeoutId = controller
    ? setTimeout(() => controller.abort(), 15000)
    : null;

  let response: Response;
  try {
    response = await fetch(url, {
      ...options,
      signal: options?.signal ?? controller?.signal,
      headers: {
        ...headers,
        ...options?.headers,
      },
    });
  } catch (err: unknown) {
    if (err instanceof Error && err.name === "AbortError") {
      throw new ApiError("Request timed out while contacting STAGE backend.", 504);
    }
    throw err;
  } finally {
    if (timeoutId !== null) clearTimeout(timeoutId);
  }

  if (!response.ok) {
    let errorMessage = `HTTP error ${response.status}: ${response.statusText}`;
    try {
      const errorJson = await response.json();
      if (errorJson.detail) {
        errorMessage = errorJson.detail;
      }
    } catch {
      // Use fallback error message
    }
    throw new ApiError(errorMessage, response.status);
  }

  return response.json() as Promise<T>;
}

export const api = {
  // Authentication (PostgreSQL v3)
  login: (payload: { email: string; password?: string; demoRole?: string }) => {
    if (payload.demoRole && !payload.password) {
      return request<{ token: string; user: User }>("/api/v3/auth/demo-login", {
        method: "POST",
        body: JSON.stringify({ role: payload.demoRole }),
      });
    }
    return request<{ token: string; user: User }>("/api/v3/auth/login", {
      method: "POST",
      body: JSON.stringify({ email: payload.email, password: payload.password || "" }),
    });
  },
  v3Login: (payload: { email: string; password: string }) =>
    request<{ token: string; user: User }>("/api/v3/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  demoLogin: (payload: { role: RoleType | "admin"; userId?: string }) =>
    request<{ token: string; user: User }>("/api/v3/auth/demo-login", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  register: (payload: {
    name: string;
    email: string;
    password?: string;
    role: RoleType | "admin";
    avatarUrl?: string;
    bio?: string;
    artForm?: string;
    handle?: string;
    venueName?: string;
    city?: string;
    organization?: string;
    focusArea?: string;
  }) =>
    request<{ token: string; user: User }>("/api/v3/auth/register", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getMe: () => request<User>("/api/v3/auth/me"),
  logout: () =>
    request<{ status: string; message: string }>("/api/v3/auth/logout", {
      method: "POST",
    }),

  // Venues (PostgreSQL v3)
  getVenues: () => request<StageVenue[]>("/api/v3/venues"),
  getV3Venues: () => request<StageVenue[]>("/api/v3/venues"),
  getV3Events: () => request<PerformanceEvent[]>("/api/v3/events"),
  getV3Causes: () => request<SocialCause[]>("/api/v3/causes"),
  getVenue: (venueId: string) => request<StageVenue>(`/api/v3/venues/${venueId}`),
  createVenue: (venue: Omit<StageVenue, "id" | "isDemonstration">) =>
    request<StageVenue>("/api/v3/venues", {
      method: "POST",
      body: JSON.stringify(venue),
    }),
  updateVenueAvailability: (
    venueId: string,
    payload: {
      availabilityStatus?: string;
      availabilityNotice?: string;
      blockedDates?: string[];
      availableDays?: string[];
      reason?: string;
    }
  ) =>
    request<StageVenue>(`/api/v3/venues/${venueId}/availability`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  unpublishVenue: (venueId: string, reason?: string) =>
    request<StageVenue>(`/api/v3/venues/${venueId}/unpublish`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  publishVenue: (venueId: string, reason?: string) =>
    request<StageVenue>(`/api/v3/venues/${venueId}/publish`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),

  // Performance Requests (PostgreSQL v3)
  getRequests: () => request<PerformanceRequest[]>("/api/v3/requests"),
  getRequest: (id: string) => request<PerformanceRequest>(`/api/v3/requests/${id}`),
  createRequest: (
    req: Omit<PerformanceRequest, "id" | "status" | "createdAt">
  ) =>
    request<PerformanceRequest>("/api/v3/requests", {
      method: "POST",
      body: JSON.stringify(req),
    }),
  updateRequest: (
    requestId: string,
    updates: Partial<PerformanceRequest>
  ) =>
    request<PerformanceRequest>(`/api/v3/requests/${requestId}`, {
      method: "PUT",
      body: JSON.stringify(updates),
    }),
  withdrawRequest: (requestId: string, reason?: string) =>
    request<PerformanceRequest>(`/api/v3/requests/${requestId}/withdraw`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  resubmitRequest: (requestId: string) =>
    request<PerformanceRequest>(`/api/v3/requests/${requestId}/resubmit`, {
      method: "POST",
    }),
  updateRequestStatus: (
    requestId: string,
    status: "approved" | "rejected" | "pending" | "returned" | "withdrawn",
    reviewNote?: string
  ) =>
    request<PerformanceRequest>(`/api/v3/requests/${requestId}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status, reviewNote }),
    }),

  // Open Talent Opportunities & Applications (PostgreSQL v3)
  getTalentOpportunities: () => request<PerformanceEvent[]>("/api/v3/talent/opportunities"),
  getMyTalentOpportunities: () => request<PerformanceEvent[]>("/api/v3/talent/opportunities/my"),
  getIncomingTalentApplications: () => request<TalentApplication[]>("/api/v3/talent/applications/incoming"),
  getOpportunityApplications: (eventId: string) =>
    request<TalentApplication[]>(`/api/v3/talent/opportunities/${eventId}/applications`),
  applyToTalentOpportunity: (
    eventId: string,
    payload: {
      artForm: string;
      sampleWorkUrl?: string;
      statement?: string;
      technicalRequirements?: string;
    }
  ) =>
    request<TalentApplication>(`/api/v3/talent/opportunities/${eventId}/apply`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getMyTalentApplications: () => request<TalentApplication[]>("/api/v3/talent/applications/my"),
  getTalentApplication: (applicationId: string) =>
    request<TalentApplication>(`/api/v3/talent/applications/${applicationId}`),
  withdrawTalentApplication: (applicationId: string, reason?: string) =>
    request<TalentApplication>(`/api/v3/talent/applications/${applicationId}/withdraw`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  updateTalentApplicationStatus: (applicationId: string, status: string, reason?: string) =>
    request<TalentApplication>(`/api/v3/talent/applications/${applicationId}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status, reason }),
    }),

  // Events & Bookings (PostgreSQL v3)
  getEvents: () => request<PerformanceEvent[]>("/api/v3/events"),
  createEvent: (payload: {
    title: string;
    artForm: string;
    subGenre?: string;
    date: string;
    time: string;
    venueId?: string;
    venueName?: string;
    city?: string;
    totalSeats?: number;
    priceLabel?: string;
    description?: string;
    imageUrl?: string;
    eventModel: "model_1_commercial" | "model_2_open_talent" | "model_3_cause_driven";
    ticketingType: "paid_pass" | "free_rsvp" | "open_walkin";
    performerId?: string;
    performerName?: string;
    performerHandle?: string;
    ticketPrice?: number;
    causeId?: string;
    causeName?: string;
    causePercentage?: number;
    performerPercentage?: number;
    venuePercentage?: number;
    beneficiaryName?: string;
    verificationTier?: string;
    attendanceMode?: "seated" | "standing" | "mixed";
    seatedAttendance?: number;
    standingAttendance?: number;
    mixedCapacityLimit?: number;
  }) =>
    request<PerformanceEvent>("/api/v3/events", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getBookings: () => request<AudienceBooking[]>("/api/v3/bookings"),
  createBooking: async (payload: {
    eventId: string;
    ticketCount: number;
    attendeeName: string;
    attendeeEmail: string;
    purchaserPhone?: string;
    attendees?: Array<{ fullName: string; age: number }>;
    paymentMethod?: "upi" | "credit_card" | "debit_card" | "net_banking" | "digital_wallet";
    paymentStatus?: "pending" | "processing" | "successful" | "failed" | "cancelled";
    paymentAmount?: number;
    idempotencyKey?: string;
    simulatedOutcome?: "successful" | "failed" | "cancelled";
    holdId?: string;
  }): Promise<AudienceBooking> => {
    const res = await request<{ booking: AudienceBooking; passes: import("@/types").DigitalPassItem[] }>("/api/v3/bookings", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    return res.booking;
  },
  createV3Booking: (payload: {
    eventId: string;
    ticketCount: number;
    attendeeName: string;
    attendeeEmail: string;
    purchaserPhone?: string;
    attendees?: Array<{ fullName: string; age: number }>;
    paymentMethod?: "upi" | "credit_card" | "debit_card" | "net_banking" | "digital_wallet";
    paymentStatus?: "pending" | "processing" | "successful" | "failed" | "cancelled";
    paymentAmount?: number;
    idempotencyKey?: string;
    simulatedOutcome?: "successful" | "failed" | "cancelled";
    holdId?: string;
  }) =>
    request<{ booking: AudienceBooking; passes: import("@/types").DigitalPassItem[] }>("/api/v3/bookings", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  cancelBooking: (bookingId: string, reason?: string) =>
    request<AudienceBooking>(`/api/v3/bookings/${bookingId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ reason: reason || "Cancelled by attendee" }),
    }),

  // Causes & Contributions (PostgreSQL v3)
  getCauses: () => request<SocialCause[]>("/api/v3/causes"),
  getCause: (causeId: string) => request<SocialCause>(`/api/v3/causes/${causeId}`),
  createCause: (
    cause: Omit<
      SocialCause,
      "id" | "currentAmount" | "linkedPerformancesCount" | "isDemonstration"
    >
  ) =>
    request<SocialCause>("/api/v3/causes", {
      method: "POST",
      body: JSON.stringify(cause),
    }),
  updateCause: (
    causeId: string,
    payload: Partial<SocialCause> & { reason?: string }
  ) =>
    request<SocialCause>(`/api/v3/causes/${causeId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  pauseCause: (causeId: string, reason?: string) =>
    request<SocialCause>(`/api/v3/causes/${causeId}/pause`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  resumeCause: (causeId: string, reason?: string) =>
    request<SocialCause>(`/api/v3/causes/${causeId}/resume`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  withdrawCause: (causeId: string, reason?: string) =>
    request<SocialCause>(`/api/v3/causes/${causeId}/withdraw`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  getCauseHistory: (causeId: string) =>
    request<CauseChangeHistoryEntry[]>(`/api/v3/causes/${causeId}/history`),
  getContributions: () => request<LedgerEntry[]>("/api/v3/contributions"),
  makeVoluntaryContribution: async (
    causeId: string,
    payload: {
      amount: number;
      donorName?: string;
      donorEmail?: string;
      eventId?: string;
      paymentMethod?: "upi" | "credit_card" | "debit_card" | "net_banking" | "digital_wallet";
      paymentAmount?: number;
      idempotencyKey?: string;
      simulatedOutcome?: "successful" | "failed" | "cancelled";
    }
  ): Promise<LedgerEntry> => {
    const res = await request<{ contribution: LedgerEntry; settlement?: any }>(`/api/v3/causes/${causeId}/contribute`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    return res.contribution;
  },

  // Notifications (PostgreSQL v3)
  getNotifications: () =>
    request<PlatformNotification[]>("/api/v3/notifications"),
  markNotificationRead: (id: string) =>
    request<{ status: string; id: string; read: boolean }>(`/api/v3/notifications/${id}/read`, {
      method: "PATCH",
    }),
  markAllNotificationsRead: (role?: string) =>
    request<{ status: string; message: string }>(role ? `/api/v3/notifications/mark-all-read?role=${role}` : "/api/v3/notifications/mark-all-read", {
      method: "POST",
    }),

  // Health & System Diagnostics
  checkHealth: () => request<{ status: string }>("/health"),
  getEventStats: () => request<{
    status: string;
    kafka_connected: boolean;
    broker: string;
    topic: string;
    outbox: any;
    consumers: any;
  }>("/api/events/stats"),
  getAdminOutboxStats: () => request<any>("/api/v3/events/outbox/stats"),
  getDeadLetterEvents: (limit: number = 50) => request<any[]>(`/api/v3/events/outbox/dead-letter?limit=${limit}`),
  redriveOutboxEvent: (eventId: string, reason?: string) =>
    request<any>(`/api/v3/events/outbox/${eventId}/redrive`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  getVenueCacheStats: () => request<{
    redis_connected: boolean;
    namespace: string;
    generation: number;
    cached_keys: number;
    hits: number;
    misses: number;
    hit_rate: string;
  }>("/api/venues/cache/stats"),

  // AI Command Centre
  executeAiCommand: (payload: {
    user_id: string;
    message: string;
    session_id?: string;
  }) =>
    request<AiCommandResponse>("/api/ai/command", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // User Settings & Profile (PostgreSQL v3)
  getUserSettings: () => request<import("@/types").UserSettings>("/api/v3/users/me/settings"),
  updateUserSettings: (settings: Partial<import("@/types").UserSettings>) =>
    request<import("@/types").UserSettings>("/api/v3/users/me/settings", {
      method: "PUT",
      body: JSON.stringify(settings),
    }),
  updateUserProfile: (profile: { name?: string; bio?: string; avatar_url?: string }) =>
    request<User>("/api/v3/users/me/profile", {
      method: "PUT",
      body: JSON.stringify(profile),
    }),
  changePassword: (payload: { current_password: string; new_password: string }) =>
    request<{ status: string; message: string }>("/api/v3/users/me/change-password", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Calendar & Reminders (PostgreSQL v3)
  getReminders: () =>
    request<{ reminders: import("@/types").ReminderItem[]; total: number }>("/api/v3/users/me/reminders"),
  getCalendarExportUrl: () => `${API_BASE_URL}/api/users/me/calendar.ics`,

  // External Auth & Phone
  getOAuthProviders: () =>
    request<import("@/types").OAuthProvidersStatus>("/api/auth/oauth/providers"),
  sendPhoneOtp: (phone: string) =>
    request<{ status: string; phone: string; message: string; testOtp: string }>("/api/auth/phone/send-otp", {
      method: "POST",
      body: JSON.stringify({ phone }),
    }),
  verifyPhoneOtp: (payload: { phone: string; code: string; role?: string; name?: string }) =>
    request<{ token: string; user: User }>("/api/auth/phone/verify-otp", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Digital Passes & QR Verification (PostgreSQL v3)
  getPassForBooking: (bookingId: string) =>
    request<any>(`/api/v3/passes/booking/${bookingId}`),
  getMyPasses: () =>
    request<import("@/types").DigitalPassItem[]>("/api/v3/passes/my-passes/details"),
  verifyPassToken: (token: string) =>
    request<{ valid: boolean; status: string; message: string; passDetails?: any }>(`/api/v3/passes/verify/${encodeURIComponent(token)}`),
  checkInPass: (token: string, deviceInfo?: string) =>
    request<{ status: string; message: string; passDetails: any }>("/api/v3/passes/check-in", {
      method: "POST",
      body: JSON.stringify({ token, device_info: deviceInfo || "web-scanner" }),
    }),
  getCheckinAudits: () =>
    request<any[]>("/api/v3/passes/audit/check-ins"),

  // Reminders Management (PostgreSQL v3)
  getUserReminders: () =>
    request<{ pending: any[]; completed: any[]; missed: any[]; total: number; timezone: string }>("/api/v3/reminders"),
  createReminder: (payload: { title: string; target_date: string; target_time?: string; venue?: string; category?: string; advance_hours?: number }) =>
    request<any>("/api/v3/reminders", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  rescheduleReminder: (reminderId: string, newDate: string, newTime?: string) =>
    request<{ status: string; message: string }>(`/api/v3/reminders/${reminderId}/reschedule`, {
      method: "PATCH",
      body: JSON.stringify({ new_date: newDate, new_time: newTime || "19:00" }),
    }),
  updateReminderStatus: (reminderId: string, status: "pending" | "completed" | "cancelled") =>
    request<{ status: string; message: string }>(`/api/v3/reminders/${reminderId}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
  deleteReminder: (reminderId: string) =>
    request<{ status: string; message: string }>(`/api/v3/reminders/${reminderId}`, {
      method: "DELETE",
    }),

  // Financial Settlements & Ledger (PostgreSQL v3)
  previewAllocation: (
    grossAmount: number,
    perfPct?: number,
    causePct?: number,
    venuePct?: number,
    refundsAndDeductions?: number
  ) =>
    request<{ status: string; allocation: any; disclaimer: string }>("/api/v3/settlements/calculate-preview", {
      method: "POST",
      body: JSON.stringify({
        gross_amount: grossAmount,
        refunds_and_deductions: refundsAndDeductions ?? 0.0,
        cause_pct: causePct ?? 70.0,
        performer_pct: perfPct ?? 15.0,
        venue_pct: venuePct ?? 15.0,
        platform_pct: 0.0,
      }),
    }),
  listSettlements: (status?: string) =>
    request<any[]>(status ? `/api/v3/settlements?status=${status}` : "/api/v3/settlements"),
  getSettlement: async (settlementId: string) => {
    const res = await request<{ settlement: any; allocation?: any; ledger?: any[] }>(`/api/v3/settlements/${settlementId}`);
    return {
      settlement: res.settlement,
      reconciliation: res.allocation ?? null,
    };
  },
  executeSettlement: async (settlementId: string) => {
    const settlement = await request<any>(`/api/v3/settlements/${settlementId}/execute`, {
      method: "POST",
    });
    return {
      status: "success",
      message: "Settlement executed",
      settlement,
      reconciliation: null,
    };
  },
  auditSettlement: (settlementId: string) =>
    request<any>(`/api/v3/settlements/${settlementId}/allocations`),
  getSettlementFormulaAudit: () =>
    request<any>("/api/settlements/audit/formula-impact"),

  // Municipal Benefit Intimation Documents (Structured Lifecycle)
  listMunicipalIntimations: () =>
    request<import("@/types").MunicipalIntimationDocument[]>("/api/civic/intimation-letters"),
  getMunicipalIntimation: (docId: string) =>
    request<import("@/types").MunicipalIntimationDocument>(`/api/civic/intimation-letters/${docId}`),
  generateMunicipalIntimation: (payload: {
    causeId?: string;
    eventId?: string;
    venueId?: string;
    eventDate?: string;
    expectedAttendance?: number;
    attendanceMode?: "seated" | "standing" | "mixed";
    seatedAttendance?: number;
    standingAttendance?: number;
    mixedCapacityLimit?: number;
    recipient?: { authorityName?: string; department?: string; address?: string };
    useGemini?: boolean;
  }) =>
    request<import("@/types").MunicipalIntimationDocument>("/api/civic/intimation-letters/generate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateMunicipalIntimation: (
    docId: string,
    payload: {
      renderedText?: string;
      recipient?: { authorityName?: string; department?: string; address?: string };
      expectedAttendance?: number;
      attendanceMode?: "seated" | "standing" | "mixed";
      seatedAttendance?: number;
      standingAttendance?: number;
      mixedCapacityLimit?: number;
      eventDate?: string;
      reason?: string;
    }
  ) =>
    request<import("@/types").MunicipalIntimationDocument>(`/api/civic/intimation-letters/${docId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  transitionMunicipalIntimationStatus: (
    docId: string,
    status: import("@/types").MunicipalDocumentStatus,
    note?: string
  ) =>
    request<import("@/types").MunicipalIntimationDocument>(`/api/civic/intimation-letters/${docId}/status`, {
      method: "POST",
      body: JSON.stringify({ status, note }),
    }),

  // AI Performance & Streaming
  getAiPerformanceMetrics: () =>
    request<any>("/api/ai/performance-metrics"),

  // Unified Context Gateway (UCG) & Native Device Productivity
  getUcgDevices: () => request<any[]>("/api/ucg/devices"),
  requestDevicePairing: (deviceName: string, platform: string = "darwin") =>
    request<{ pairing_code: string; expires_at: string; expires_in_seconds: number; instruction: string }>(
      "/api/ucg/pair/request",
      {
        method: "POST",
        body: JSON.stringify({ device_name: deviceName, platform }),
      }
    ),
  revokeUcgDevice: (deviceId: string) =>
    request<{ status: string; message: string }>(`/api/ucg/devices/${deviceId}`, {
      method: "DELETE",
    }),
  getDeviceCapabilities: (deviceId: string) =>
    request<any>(`/api/ucg/devices/${deviceId}/capabilities`),
  previewBookingSync: (bookingId: string, leadTimeHours: number = 2, deviceId?: string) =>
    request<any>("/api/ucg/productivity/preview", {
      method: "POST",
      body: JSON.stringify({
        booking_id: bookingId,
        lead_time_hours: leadTimeHours,
        device_id: deviceId,
      }),
    }),
  executeBookingSync: (approvalToken: string, idempotencyKey: string, deviceId?: string) =>
    request<any>("/api/ucg/productivity/execute", {
      method: "POST",
      body: JSON.stringify({
        approval_token: approvalToken,
        idempotency_key: idempotencyKey,
        device_id: deviceId,
      }),
    }),
  getUcgAuditLedger: (limit: number = 50, adapter?: string) =>
    request<any[]>(adapter ? `/api/ucg/audit?limit=${limit}&adapter=${adapter}` : `/api/ucg/audit?limit=${limit}`),

  // Milestone 25: Autonomous Event Journeys
  listMyJourneys: () => request<any[]>("/api/v3/journeys"),
  getJourneyDetail: (journeyOrBookingId: string) =>
    request<any>(`/api/v3/journeys/${encodeURIComponent(journeyOrBookingId)}`),
  listTravelOrigins: () => request<any[]>("/api/v3/journeys/origins/me"),
  saveTravelOrigin: (payload: {
    id?: string;
    origin_type: "home" | "work" | "custom";
    label: string;
    address: string;
    lat?: number;
    lng?: number;
    is_default?: boolean;
    consent_granted: boolean;
  }) =>
    request<any>("/api/v3/journeys/origins/me", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteTravelOrigin: (originId: string) =>
    request<any>(`/api/v3/journeys/origins/me/${encodeURIComponent(originId)}`, {
      method: "DELETE",
    }),
  refreshJourneyTravel: (
    journeyId: string,
    payload: {
      origin_id?: string;
      origin_label?: string;
      origin_lat?: number;
      origin_lng?: number;
      arrival_buffer_min?: number;
      travel_mode?: string;
    }
  ) =>
    request<any>(`/api/v3/journeys/${encodeURIComponent(journeyId)}/travel/refresh`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  prepareJourney: (
    bookingId: string,
    origin?: { origin_label?: string; origin_lat?: number; origin_lng?: number }
  ) =>
    request<any>(`/api/v3/journeys/prepare/${encodeURIComponent(bookingId)}`, {
      method: "POST",
      body: JSON.stringify(origin || {}),
    }),
  approveJourney: (
    journeyId: string,
    decision: "approved_all" | "approved_selected" | "deferred",
    selectedActionIds?: string[]
  ) =>
    request<any>(`/api/v3/journeys/${encodeURIComponent(journeyId)}/approve`, {
      method: "POST",
      body: JSON.stringify({ decision, selected_action_ids: selectedActionIds }),
    }),
  retryJourney: (journeyId: string) =>
    request<any>(`/api/v3/journeys/${encodeURIComponent(journeyId)}/retry`, {
      method: "POST",
    }),
  revokeJourneyConsent: (journeyId: string) =>
    request<any>(`/api/v3/journeys/${encodeURIComponent(journeyId)}/revoke`, {
      method: "POST",
    }),
  getJourneyPolicy: () => request<any>("/api/v3/journeys/policies/me"),
  updateJourneyPolicy: (updates: Record<string, any>) =>
    request<any>("/api/v3/journeys/policies/me", {
      method: "PUT",
      body: JSON.stringify(updates),
    }),

  // Event Mutations & Change History (PostgreSQL v3)
  updateEvent: (eventId: string, data: EventUpdatePayload) =>
    request<PerformanceEvent>(`/api/v3/events/${eventId}`, {
      method: "PUT",
      body: JSON.stringify(data),
    }),
  applyStandardAllocation: (eventId: string) =>
    request<PerformanceEvent>(`/api/v3/events/${eventId}/apply-standard-allocation`, {
      method: "POST",
    }),
  getEventHistory: (eventId: string) =>
    request<EventChangeHistoryItem[]>(`/api/v3/events/${eventId}/history`),
  cancelEvent: (eventId: string, reason?: string) =>
    request<PerformanceEvent>(`/api/v3/events/${eventId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ reason: reason || "Cancelled by organiser" }),
    }),
  updateVenue: async (venueId: string, data: VenueUpdatePayload) => {
    const venue = await request<StageVenue>(`/api/v3/venues/${venueId}`, {
      method: "PUT",
      body: JSON.stringify(data),
    });
    return { status: "success", message: "Venue updated", venue };
  },

  // Help & FAQ Centre & Grounded Help Agent
  getFaqs: (query?: string, category?: string, role?: string) => {
    const params = new URLSearchParams();
    if (query) params.append("query", query);
    if (category) params.append("category", category);
    if (role) params.append("role", role);
    const qs = params.toString();
    return request<FaqItem[]>(qs ? `/api/help/faqs?${qs}` : "/api/help/faqs");
  },
  askHelpAgent: (question: string, role?: string) =>
    request<HelpAgentResponse>("/api/help/ask", {
      method: "POST",
      body: JSON.stringify({ question, role }),
    }),

  // STAGE v3 Agentic Operating Core (/api/v3/agentic)
  createAgenticTask: (payload: {
    objective: string;
    title?: string;
    instructions?: string;
    idempotencyKey?: string;
    runAsync?: boolean;
  }) =>
    request<import("@/types").AgenticTaskDetail>("/api/v3/agentic/tasks", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listAgenticTasks: (status?: string) =>
    request<import("@/types").AgenticTask[]>(
      status ? `/api/v3/agentic/tasks?status=${encodeURIComponent(status)}` : "/api/v3/agentic/tasks"
    ),
  getAgenticTask: (taskId: string) =>
    request<import("@/types").AgenticTaskDetail>(`/api/v3/agentic/tasks/${taskId}`),
  getAgenticTaskSteps: (taskId: string) =>
    request<import("@/types").AgenticTaskDetail["steps"]>(`/api/v3/agentic/tasks/${taskId}/steps`),
  getAgenticTaskActivity: (taskId: string) =>
    request<Array<Record<string, unknown>>>(`/api/v3/agentic/tasks/${taskId}/activity`),
  listAgenticDelegations: () =>
    request<Array<{
      id: string;
      granting_user_id: string;
      requesting_user_id: string;
      target_user_id: string;
      allowed_tools: string[];
      status: string;
      expires_at?: string;
      created_at?: string;
    }>>("/api/v3/agentic/delegations"),
  createAgenticDelegation: (payload: {
    requesting_user_id: string;
    target_user_id: string;
    allowed_tools: string[];
    objective_id?: string;
    expires_in_hours?: number;
  }) =>
    request<any>("/api/v3/agentic/delegations", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  approveAgenticDelegation: (delegationId: string) =>
    request<any>(`/api/v3/agentic/delegations/${delegationId}/approve`, {
      method: "POST",
    }),
  revokeAgenticDelegation: (delegationId: string) =>
    request<any>(`/api/v3/agentic/delegations/${delegationId}/revoke`, {
      method: "POST",
    }),
  pauseAgenticTask: (taskId: string) =>
    request<import("@/types").AgenticTask>(`/api/v3/agentic/tasks/${taskId}/pause`, {
      method: "POST",
    }),
  resumeAgenticTask: (taskId: string) =>
    request<import("@/types").AgenticTask>(`/api/v3/agentic/tasks/${taskId}/resume`, {
      method: "POST",
    }),
  cancelAgenticTask: (taskId: string) =>
    request<import("@/types").AgenticTask>(`/api/v3/agentic/tasks/${taskId}/cancel`, {
      method: "POST",
    }),
  listAgenticApprovals: (status?: string) =>
    request<import("@/types").AgenticApproval[]>(
      status ? `/api/v3/agentic/approvals?status=${encodeURIComponent(status)}` : "/api/v3/agentic/approvals"
    ),
  decideAgenticApproval: (approvalId: string, approved: boolean, decisionNote?: string) =>
    request<{ approval: import("@/types").AgenticApproval; task: import("@/types").AgenticTask }>(
      `/api/v3/agentic/approvals/${approvalId}/decision`,
      {
        method: "POST",
        body: JSON.stringify({ approved, decisionNote }),
      }
    ),
  listAgenticPolicies: () =>
    request<import("@/types").AgenticPolicy[]>("/api/v3/agentic/policies"),
  updateAgenticPolicy: (
    policyId: string,
    payload: { autonomyLevel?: string; requiresApproval?: boolean; enabled?: boolean }
  ) =>
    request<import("@/types").AgenticPolicy>(`/api/v3/agentic/policies/${policyId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  listAgenticSchedules: (taskId?: string) =>
    request<import("@/types").SchedulingWorkspaceResponse>(
      taskId ? `/api/v3/agentic/schedules?task_id=${encodeURIComponent(taskId)}` : "/api/v3/agentic/schedules"
    ),
  syncAgenticScheduleItem: (itemId: string) =>
    request<import("@/types").AgenticScheduleItem>(`/api/v3/agentic/schedule-items/${itemId}/sync`, {
      method: "POST",
    }),
  cancelAgenticScheduleItem: (itemId: string) =>
    request<import("@/types").AgenticScheduleItem>(`/api/v3/agentic/schedule-items/${itemId}/cancel`, {
      method: "POST",
    }),
  listAgenticComms: (taskId?: string) =>
    request<import("@/types").CommsWorkspaceResponse>(
      taskId ? `/api/v3/agentic/comms?task_id=${encodeURIComponent(taskId)}` : "/api/v3/agentic/comms"
    ),
  listCommsAccounts: () =>
    request<import("@/types").CommunicationAccount[]>("/api/v3/agentic/comms/accounts"),
  startGmailOAuth: (redirectUri: string) =>
    request<{ authorization_url: string; state: string }>("/api/v3/agentic/comms/oauth/gmail/start", {
      method: "POST",
      body: JSON.stringify({ redirectUri }),
    }),
  completeGmailOAuth: (payload: { code: string; redirectUri: string; state: string }) =>
    request<import("@/types").CommunicationAccount>("/api/v3/agentic/comms/oauth/gmail/callback", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  sendAgenticMessage: (messageId: string) =>
    request<import("@/types").CommunicationMessage>(`/api/v3/agentic/comms/messages/${messageId}/send`, {
      method: "POST",
    }),
  createAgenticCommsDraft: (payload: {
    recipientType: string;
    recipientName: string;
    recipientEmail?: string;
    subject: string;
    bodyText: string;
    taskId?: string;
    actionCategory?: string;
    attachments?: Array<{ filename: string; mime_type?: string; content_base64: string }>;
  }) =>
    request<import("@/types").CommunicationMessage>("/api/v3/agentic/comms/messages", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  removeAgenticCommsAttachment: (messageId: string, attachmentId: string) =>
    request<import("@/types").CommunicationMessage>(
      `/api/v3/agentic/comms/messages/${encodeURIComponent(messageId)}/attachments/${encodeURIComponent(attachmentId)}`,
      { method: "DELETE" }
    ),
  revokeCommsAccount: (accountId: string) =>
    request<import("@/types").CommunicationAccount>(`/api/v3/agentic/comms/accounts/${accountId}`, {
      method: "DELETE",
    }),
  syncCommsInbox: (accountId: string) =>
    request<{ status: string; history_cursor?: string; processed_replies: number }>(
      `/api/v3/agentic/comms/accounts/${accountId}/sync-inbox`,
      { method: "POST" }
    ),
  listCivicCases: (eventId?: string) =>
    request<import("@/types").CivicPermissionCase[]>(
      eventId ? `/api/v3/agentic/civic-cases?event_id=${encodeURIComponent(eventId)}` : "/api/v3/agentic/civic-cases"
    ),
  listCivicAuthorities: (params?: { jurisdiction?: string; city?: string }) => {
    const qs = new URLSearchParams();
    if (params?.jurisdiction) qs.set("jurisdiction", params.jurisdiction);
    if (params?.city) qs.set("city", params.city);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<import("@/types").CivicAuthority[]>(`/api/v3/agentic/civic-authorities${suffix}`);
  },
  assessCivicPermissions: (payload: Record<string, any>) =>
    request<Record<string, any>>("/api/v3/agentic/civic-cases/assess", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  createCivicCase: (payload: Record<string, any>) =>
    request<import("@/types").CivicPermissionCase>("/api/v3/agentic/civic-cases", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getCivicCaseDetail: (caseId: string) =>
    request<{ case: import("@/types").CivicPermissionCase; activities: Array<Record<string, any>> }>(
      `/api/v3/agentic/civic-cases/${caseId}`
    ),
  prepareCivicDocument: (caseId: string, payload: { documentTitle?: string; applicationData?: Record<string, any> }) =>
    request<{ case: import("@/types").CivicPermissionCase; document: import("@/types").MunicipalIntimationDocument; validation_report: Record<string, any> }>(
      `/api/v3/agentic/civic-cases/${caseId}/documents`,
      { method: "POST", body: JSON.stringify(payload) }
    ),
  listCivicDocuments: (caseId: string) =>
    request<import("@/types").MunicipalIntimationDocument[]>(`/api/v3/agentic/civic-cases/${caseId}/documents`),
  submitCivicCase: (
    caseId: string,
    payload: { channel: string; approvalId?: string; subject?: string; body?: string; dispatchImmediately?: boolean }
  ) =>
    request<{ case: import("@/types").CivicPermissionCase; submission_result: Record<string, any> }>(
      `/api/v3/agentic/civic-cases/${caseId}/submit`,
      { method: "POST", body: JSON.stringify(payload) }
    ),
  scheduleCivicReminder: (
    caseId: string,
    payload: { title: string; targetDate: string; targetTime?: string; advanceHours?: number }
  ) =>
    request<{ case: import("@/types").CivicPermissionCase; reminder_id: string; timezone: string; local_iso: string }>(
      `/api/v3/agentic/civic-cases/${caseId}/reminders`,
      { method: "POST", body: JSON.stringify(payload) }
    ),
  prepareCivicCorrespondence: (caseId: string) =>
    request<{ case_id: string; message: import("@/types").CommunicationMessage }>(
      `/api/v3/agentic/civic-cases/${caseId}/correspondence`,
      { method: "POST" }
    ),

  // STAGE v3 Venues & VenueView Digital Twin (/api/v3/venues & /api/v3/venueview)
  listMyVenuesV3: () => request<StageVenue[]>("/api/v3/venues/my"),

  // STAGE v3 Provider Operations (/api/v3/provider-ops)
  getProviderVenueProfile: (venueId: string) =>
    request<{ venue: Record<string, any>; profile: Record<string, any> | null }>(
      `/api/v3/provider-ops/venues/${venueId}/profile`
    ),
  upsertProviderVenueProfile: (venueId: string, payload: Record<string, any>) =>
    request<Record<string, any>>(`/api/v3/provider-ops/venues/${venueId}/profile`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  listProviderAvailability: (venueId: string) =>
    request<{ venue_id: string; recurring_rules: any[]; active_slots: any[] }>(
      `/api/v3/provider-ops/venues/${venueId}/availability`
    ),
  createProviderAvailabilitySlot: (venueId: string, payload: Record<string, any>) =>
    request<Record<string, any>>(`/api/v3/provider-ops/venues/${venueId}/availability/slots`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listProviderBookingRequests: (venueId?: string) =>
    request<any[]>(
      venueId
        ? `/api/v3/provider-ops/booking-requests?venue_id=${encodeURIComponent(venueId)}`
        : "/api/v3/provider-ops/booking-requests"
    ),
  confirmProviderBookingRequest: (bookingRequestId: string, approvalId?: string) =>
    request<Record<string, any>>(`/api/v3/provider-ops/booking-requests/${bookingRequestId}/confirm`, {
      method: "POST",
      body: JSON.stringify({ approval_id: approvalId || null }),
    }),
  cancelProviderBookingRequest: (bookingRequestId: string) =>
    request<Record<string, any>>(`/api/v3/provider-ops/booking-requests/${bookingRequestId}/cancel`, {
      method: "POST",
    }),
  getProviderCompliance: (venueId: string) =>
    request<Record<string, any>>(`/api/v3/provider-ops/venues/${venueId}/compliance`),
  addProviderComplianceDoc: (venueId: string, payload: Record<string, any>) =>
    request<Record<string, any>>(`/api/v3/provider-ops/venues/${venueId}/compliance`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listProviderChecklists: (venueId: string) =>
    request<any[]>(`/api/v3/provider-ops/venues/${venueId}/checklists`),
  createProviderChecklist: (venueId: string, payload: Record<string, any>) =>
    request<Record<string, any>>(`/api/v3/provider-ops/venues/${venueId}/checklists`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listProviderStaffTasks: (venueId: string) =>
    request<any[]>(`/api/v3/provider-ops/venues/${venueId}/staff-tasks`),
  createProviderStaffTask: (venueId: string, payload: Record<string, any>) =>
    request<Record<string, any>>(`/api/v3/provider-ops/venues/${venueId}/staff-tasks`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateProviderStaffTaskStatus: (taskId: string, status: string) =>
    request<Record<string, any>>(`/api/v3/provider-ops/staff-tasks/${taskId}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
  getProviderSettlements: (venueId: string) =>
    request<Record<string, any>>(`/api/v3/provider-ops/venues/${venueId}/settlements`),

  // STAGE v3 Performer Operations (/api/v3/performer-ops)
  getPerformerOpsProfile: () =>
    request<{ user_id: string; base_profile: Record<string, any> | null; operations_profile: Record<string, any> | null }>(
      "/api/v3/performer-ops/profile"
    ),
  upsertPerformerOpsProfile: (payload: Record<string, any>) =>
    request<Record<string, any>>("/api/v3/performer-ops/profile", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  listPerformerPortfolio: () => request<any[]>("/api/v3/performer-ops/portfolio"),
  addPerformerPortfolioAsset: (payload: Record<string, any>) =>
    request<Record<string, any>>("/api/v3/performer-ops/portfolio", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  discoverPerformerOpportunities: (notifyNew = false) =>
    request<Record<string, any>>(
      `/api/v3/performer-ops/opportunities/discover?notify_new=${notifyNew ? "true" : "false"}`,
      { method: "POST" }
    ),
  listPerformerApplicationWorkflows: () => request<any[]>("/api/v3/performer-ops/applications"),
  preparePerformerApplication: (payload: { event_id: string; statement_override?: string }) =>
    request<Record<string, any>>("/api/v3/performer-ops/applications/prepare", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  submitPerformerApplicationWorkflow: (workflowId: string, approvalId?: string) =>
    request<Record<string, any>>(`/api/v3/performer-ops/applications/${workflowId}/submit`, {
      method: "POST",
      body: JSON.stringify({ approval_id: approvalId || null }),
    }),
  listPerformerCalendar: () => request<any[]>("/api/v3/performer-ops/calendar"),
  schedulePerformerCommitment: (payload: Record<string, any>) =>
    request<Record<string, any>>("/api/v3/performer-ops/calendar", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getPerformerEarnings: () => request<Record<string, any>>("/api/v3/performer-ops/earnings"),

  listVenueLayouts: (venueId: string) =>
    request<import("@/types").VenueLayoutVersion[]>(`/api/v3/venueview/venues/${venueId}/layouts`),

  getVenueLayoutDetail: (layoutId: string) =>
    request<import("@/types").VenueLayoutDetail>(`/api/v3/venueview/layouts/${layoutId}`),

  createVenueLayoutDraft: (payload: {
    venue_id: string;
    name: string;
    admission_mode: import("@/types").VenueViewAdmissionMode;
    calibration_status?: string;
    bounds_json?: import("@/types").VenueViewBounds;
  }) =>
    request<import("@/types").VenueLayoutVersion>("/api/v3/venueview/layouts", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateVenueLayoutDraft: (
    layoutId: string,
    payload: {
      name?: string;
      admission_mode?: import("@/types").VenueViewAdmissionMode;
      calibration_status?: string;
      bounds_json?: import("@/types").VenueViewBounds;
    }
  ) =>
    request<import("@/types").VenueLayoutVersion>(`/api/v3/venueview/layouts/${layoutId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  cloneVenueLayoutToDraft: (layoutId: string, name?: string) =>
    request<import("@/types").VenueLayoutVersion>(`/api/v3/venueview/layouts/${layoutId}/clone-draft`, {
      method: "POST",
      body: JSON.stringify(name ? { name } : {}),
    }),

  validateVenueLayoutCapacity: (layoutId: string) =>
    request<import("@/types").VenueCapacityReport>(`/api/v3/venueview/layouts/${layoutId}/capacity`),

  publishVenueLayout: (layoutId: string) =>
    request<import("@/types").VenueLayoutVersion>(`/api/v3/venueview/layouts/${layoutId}/publish`, {
      method: "POST",
    }),

  addVenueLevel: (layoutId: string, payload: { name: string; level_index: number; elevation_m?: number }) =>
    request<import("@/types").VenueLevel>(`/api/v3/venueview/layouts/${layoutId}/levels`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateVenueLevel: (layoutId: string, levelId: string, payload: { name?: string; level_index?: number; elevation_m?: number }) =>
    request<import("@/types").VenueLevel>(`/api/v3/venueview/layouts/${layoutId}/levels/${levelId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  deleteVenueLevel: (layoutId: string, levelId: string) =>
    request<{ deleted: boolean; id: string }>(`/api/v3/venueview/layouts/${layoutId}/levels/${levelId}`, {
      method: "DELETE",
    }),

  addVenueSection: (
    layoutId: string,
    payload: {
      name: string;
      code: string;
      admission_type: import("@/types").VenueViewAdmissionMode;
      capacity?: number;
      level_id?: string | null;
      pricing_tier?: string | null;
      default_price?: number;
      is_accessible?: boolean;
      position_json?: import("@/types").VenueViewPosition;
      dimensions_json?: import("@/types").VenueViewDimensions;
      display_order?: number;
    }
  ) =>
    request<import("@/types").VenueSection>(`/api/v3/venueview/layouts/${layoutId}/sections`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateVenueSection: (layoutId: string, sectionId: string, payload: Record<string, any>) =>
    request<import("@/types").VenueSection>(`/api/v3/venueview/layouts/${layoutId}/sections/${sectionId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  deleteVenueSection: (layoutId: string, sectionId: string) =>
    request<{ deleted: boolean; id: string }>(`/api/v3/venueview/layouts/${layoutId}/sections/${sectionId}`, {
      method: "DELETE",
    }),

  addVenueZone: (
    layoutId: string,
    payload: {
      section_id: string;
      name: string;
      zone_type?: string;
      capacity: number;
      area_sqm: number;
      position_json?: import("@/types").VenueViewPosition;
      dimensions_json?: import("@/types").VenueViewDimensions;
      is_accessible?: boolean;
    }
  ) =>
    request<import("@/types").VenueZone>(`/api/v3/venueview/layouts/${layoutId}/zones`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateVenueZone: (layoutId: string, zoneId: string, payload: Record<string, any>) =>
    request<import("@/types").VenueZone>(`/api/v3/venueview/layouts/${layoutId}/zones/${zoneId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  deleteVenueZone: (layoutId: string, zoneId: string) =>
    request<{ deleted: boolean; id: string }>(`/api/v3/venueview/layouts/${layoutId}/zones/${zoneId}`, {
      method: "DELETE",
    }),

  addVenueRow: (
    layoutId: string,
    payload: { section_id: string; row_label: string; row_order?: number; elevation_m?: number }
  ) =>
    request<import("@/types").VenueSeatingRow>(`/api/v3/venueview/layouts/${layoutId}/rows`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  deleteVenueRow: (layoutId: string, rowId: string) =>
    request<{ deleted: boolean; id: string }>(`/api/v3/venueview/layouts/${layoutId}/rows/${rowId}`, {
      method: "DELETE",
    }),

  generateVenueSeats: (
    layoutId: string,
    payload: {
      section_id: string;
      row_label: string;
      row_order?: number;
      elevation_m?: number;
      seat_count: number;
      starting_seat_number?: number;
      seat_spacing_m?: number;
      origin_x_m?: number;
      origin_z_m?: number;
      orientation_deg?: number;
      is_accessible?: boolean;
    }
  ) =>
    request<{ row: import("@/types").VenueSeatingRow; seats: import("@/types").VenueSeat[] }>(
      `/api/v3/venueview/layouts/${layoutId}/rows/generate-seats`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  addVenueSeat: (layoutId: string, payload: Record<string, any>) =>
    request<import("@/types").VenueSeat>(`/api/v3/venueview/layouts/${layoutId}/seats`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateVenueSeat: (layoutId: string, seatId: string, payload: Record<string, any>) =>
    request<import("@/types").VenueSeat>(`/api/v3/venueview/layouts/${layoutId}/seats/${seatId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  deleteVenueSeat: (layoutId: string, seatId: string) =>
    request<{ deleted: boolean; id: string }>(`/api/v3/venueview/layouts/${layoutId}/seats/${seatId}`, {
      method: "DELETE",
    }),

  addVenueSpatialFeature: (layoutId: string, payload: Record<string, any>) =>
    request<import("@/types").VenueSpatialFeature>(`/api/v3/venueview/layouts/${layoutId}/features`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateVenueSpatialFeature: (layoutId: string, featureId: string, payload: Record<string, any>) =>
    request<import("@/types").VenueSpatialFeature>(`/api/v3/venueview/layouts/${layoutId}/features/${featureId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  deleteVenueSpatialFeature: (layoutId: string, featureId: string) =>
    request<{ deleted: boolean; id: string }>(`/api/v3/venueview/layouts/${layoutId}/features/${featureId}`, {
      method: "DELETE",
    }),

  // STAGE v3 Audience 2D Viewer & Seat Holds (Task 22C)
  getEventVenueViewer: (eventId: string) =>
    request<import("@/types").EventVenueViewerData>(`/api/v3/venueview/events/${eventId}/viewer`),

  createEventSeatHold: (
    eventId: string,
    payload: {
      section_id: string;
      seat_ids?: string[];
      quantity?: number;
      idempotency_key?: string;
      ttl_seconds?: number;
    }
  ) =>
    request<import("@/types").VenueViewHold>(`/api/v3/venueview/events/${eventId}/holds`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listMyEventHolds: (eventId: string) =>
    request<import("@/types").VenueViewHold[]>(`/api/v3/venueview/events/${eventId}/holds/my`),

  releaseEventSeatHold: (holdId: string) =>
    request<{ id: string; status: string; released: boolean }>(`/api/v3/venueview/holds/${holdId}`, {
      method: "DELETE",
    }),

  // Task 3: Unified Agent Operations Center
  getOperationsOverview: (limit: number = 25) =>
    request<any>(`/api/v3/operations/overview?limit=${limit}`),

  getOperationsEvents: () =>
    request<any[]>("/api/v3/operations/events"),

  runEventOperations: (
    eventId: string,
    runType: "readiness_assessment" | "performer_curation" | "civic_compliance",
    options?: { idempotencyKey?: string; asyncMode?: boolean }
  ) =>
    request<any>(`/api/v3/operations/events/${eventId}/run`, {
      method: "POST",
      body: JSON.stringify({
        run_type: runType,
        idempotency_key: options?.idempotencyKey,
        async_mode: options?.asyncMode ?? true,
      }),
    }),

  getOperationsRunDetail: (taskId: string) =>
    request<any>(`/api/v3/operations/runs/${taskId}`),

  planCorrectiveActions: (taskId: string, idempotencyKey?: string) =>
    request<any>(`/api/v3/operations/runs/${taskId}/corrective-actions/plan`, {
      method: "POST",
      body: JSON.stringify({ idempotency_key: idempotencyKey }),
    }),

  executeCorrectiveAction: (taskId: string, actionId: string) =>
    request<any>(`/api/v3/operations/runs/${taskId}/corrective-actions/${actionId}/execute`, {
      method: "POST",
    }),

  decideOperationsApproval: (approvalId: string, approved: boolean, decisionNote?: string) =>
    request<any>(`/api/v3/operations/approvals/${approvalId}/decide`, {
      method: "POST",
      body: JSON.stringify({ approved, decision_note: decisionNote }),
    }),

  getOperationsJourneys: () =>
    request<any[]>("/api/v3/operations/journeys"),
};
