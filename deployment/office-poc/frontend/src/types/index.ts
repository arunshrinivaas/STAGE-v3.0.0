export type ArtCategory =
  | "All"
  | "Music"
  | "Dance"
  | "Theatre"
  | "Spoken Word"
  | "Street Performance";

export type RoleType = "performer" | "provider" | "audience" | "organiser";
export type UserRole = RoleType | "admin";

export interface User {
  id: string;
  name: string;
  email: string;
  role: UserRole;
  handle?: string;
  avatarUrl?: string;
  bio?: string;
  createdAt?: string;
}

export interface RequestStatusHistoryEntry {
  timestamp: string;
  action: string;
  fromStatus?: string;
  toStatus: string;
  actorRole: string;
  actorName?: string;
  note?: string;
}

export interface PerformanceEvent {
  id: string;
  title: string;
  performer: {
    name: string;
    handle: string;
    avatarUrl: string;
    bio: string;
  };
  artForm: Exclude<ArtCategory, "All">;
  subGenre: string;
  date: string;
  time: string;
  dateTimeISO: string;
  location: {
    venueName: string;
    neighborhood: string;
    city: string;
    isIndoor: boolean;
  };
  seats: {
    total: number;
    available: number;
    priceLabel: string;
    status: "available" | "limited" | "sold_out" | "cancelled" | string;
  };
  imageUrl: string;
  description: string;
  linkedCause?: {
    id: string;
    name: string;
    percentageContribution: number;
  };
  isDemonstration: boolean;
  status?: "scheduled" | "cancelled" | "completed" | string;
  seatStatus?: "available" | "limited" | "sold_out" | "cancelled" | string;
  seat_status?: "available" | "limited" | "sold_out" | "cancelled" | string;
  featured?: boolean;
  eventModel?: "model_1_commercial" | "model_2_open_talent" | "model_3_cause_driven";
  event_model?: "model_1_commercial" | "model_2_open_talent" | "model_3_cause_driven";
  ticketingType?: "paid_pass" | "free_rsvp" | "open_walkin";
  ticketing_type?: "paid_pass" | "free_rsvp" | "open_walkin";
  allocationSummary?: string;
  allocation_summary?: string;
  verificationTier?: string;
  verification_tier?: string;
  causePercentage?: number;
  cause_percentage?: number;
  performerPercentage?: number;
  performer_percentage?: number;
  venuePercentage?: number;
  venue_percentage?: number;
  allocationComplete?: boolean;
  allocation_complete?: boolean;
  revenueBase?: string;
  revenue_base?: string;
  allocationSource?: string;
  isLegacyAllocation?: boolean;
  attendanceMode?: "seated" | "standing" | "mixed";
  seatedAttendance?: number;
  standingAttendance?: number;
  mixedCapacityLimit?: number;
}

export interface StageVenue {
  id: string;
  name: string;
  venueType: string;
  location: {
    address: string;
    neighborhood: string;
    city: string;
  };
  capacity: {
    seated: number;
    standing: number;
    formatted: string;
  };
  suitableCategories: Array<Exclude<ArtCategory, "All">>;
  amenities: string[];
  availabilityNotice: string;
  availabilityStatus: "open_slots" | "curated_application" | "weekend_only";
  host: {
    name: string;
    role: string;
    policy: string;
  };
  imageUrl: string;
  isDemonstration: boolean;
}

export interface SocialCause {
  id: string;
  title: string;
  tagline: string;
  description: string;
  targetAmount: number;
  currentAmount: number;
  currency: string;
  linkedPerformancesCount: number;
  organizer: {
    name: string;
    type: string;
    verified: boolean;
  };
  focusArea: string;
  imageUrl: string;
  isDemonstration: boolean;
  organizer_id?: string;
  organizerId?: string;
  status?: "active" | "paused" | "withdrawn" | string;
  updatedAt?: string;
  pausedAt?: string;
  withdrawnAt?: string;
  statusReason?: string;
}

export interface TalentApplication {
  id: string;
  eventId: string;
  eventTitle?: string;
  performerId: string;
  performerName: string;
  performerHandle?: string;
  artForm: string;
  sampleWorkUrl?: string;
  statement?: string;
  technicalRequirements?: string;
  status: "submitted" | "under_review" | "accepted" | "rejected" | "withdrawn" | string;
  statusReason?: string;
  appliedAt: string;
  updatedAt?: string;
  withdrawnAt?: string;
}

export interface CauseChangeHistoryEntry {
  id: string;
  causeId: string;
  actorId: string;
  actorName?: string;
  actorRole: string;
  changeType: string;
  changedFields: string[];
  previousValues: Record<string, any>;
  newValues: Record<string, any>;
  reason?: string;
  createdAt: string;
}

export interface PerformanceRequest {
  id: string;
  performerId: string;
  performerName: string;
  performerHandle: string;
  title: string;
  artForm: Exclude<ArtCategory, "All">;
  preferredLocation: string;
  venueId?: string;
  venueName?: string;
  date: string;
  time?: string;
  expectedAudienceSize: number;
  budget: number;
  currency: string;
  description: string;
  status: "pending" | "approved" | "rejected" | "returned" | "withdrawn";
  createdAt: string;
  reviewNote?: string;
  technicalRider?: string;
  durationMinutes?: number;
  notes?: string;
  updatedAt?: string;
  statusHistory?: RequestStatusHistoryEntry[];
  withdrawnAt?: string;
  withdrawalReason?: string;
}

export interface AudienceBooking {
  id: string;
  bookingCode: string;
  eventId: string;
  eventTitle: string;
  eventArtForm: string;
  eventDate: string;
  eventTime: string;
  venueName: string;
  city: string;
  ticketCount: number;
  totalPaid: number;
  currency: string;
  attendeeName: string;
  attendeeEmail: string;
  purchaserPhone?: string;
  attendees?: Array<{ fullName: string; age: number }>;
  linkedCauseName?: string;
  causeContributionAmount?: number;
  bookedAt: string;
  qrCodePlaceholder: string;
  status: "confirmed" | "attended" | "cancelled";
  bookingType?: "paid_pass" | "free_rsvp" | "open_walkin";
  isSimulated?: boolean;
  paymentStatus?: string;
  paymentMethod?: string;
  transactionRef?: string;
  cancelledAt?: string;
  cancellationReason?: string;
  refundStatus?: "pending" | "completed" | "failed" | "not_applicable" | "none" | string;
  refundAmount?: number;
}

export interface DigitalPassItem {
  id?: string;
  passId: string;
  bookingId: string;
  eventId: string;
  bookingCode: string;
  verificationToken: string;
  verificationUrl: string;
  status: "valid" | "used" | "cancelled" | "revoked";
  issuedAt: string;
  usedAt?: string | null;
  ticketCount: number;
  totalPaid: number;
  attendeeName: string;
  attendeeEmail: string;
  linkedCauseName?: string;
  causeContributionAmount?: number;
  bookedAt: string;
  eventTitle: string;
  eventDate: string;
  eventTime: string;
  venueName: string;
  city: string;
  imageUrl?: string;
  artForm?: string;
  subGenre?: string;
  eventModel?: string;
  ticketingType?: string;
}

export interface PlatformNotification {
  id: string;
  role: RoleType;
  title: string;
  message: string;
  timestamp: string;
  read: boolean;
  type: "request" | "approval" | "booking" | "cause" | "system";
}

export interface LedgerEntry {
  id: string;
  causeId: string;
  causeTitle: string;
  eventId: string;
  eventTitle: string;
  performerName: string;
  venueName: string;
  date: string;
  ticketsSold: number;
  grossProceeds: number;
  pledgedPercentage: number;
  impactAmount: number;
  currency: string;
  isSimulated?: boolean;
  campaignEligibility?: string;
  paymentStatus?: string;
  settlementStatus?: string;
  verificationStatus?: string;
  contributionType?: string;
  paymentMethod?: string;
  transactionRef?: string;
}

export interface AgentExecutionEvent {
  agent_name: string;
  event_type: string;
  tool_name?: string | null;
  tool_input?: Record<string, unknown> | null;
  tool_output?: unknown;
  message?: string | null;
  timestamp: number;
}

export interface AiCommandResponse {
  session_id: string;
  final_response: string;
  selected_specialist_agents: string[];
  execution_status: string;
  execution_mode: string;
  agent_execution_events: AgentExecutionEvent[];
  model_used: string;
  created_at: string;
}

export interface UserSettings {
  user_id: string;
  theme: "light" | "dark" | "system";
  layout_density: "comfortable" | "compact";
  email_notifications: boolean;
  booking_confirmations: boolean;
  request_status_updates: boolean;
  cause_updates: boolean;
  ai_recommendations: boolean;
  proactive_ai_assistance: boolean;
  ai_notification_preferences: "all" | "urgent" | "none";
  preferred_recommendation_categories: string[];
  calendar_sync_enabled: boolean;
  calendar_provider: "download_ics" | "google" | "apple";
  reminder_advance_hours: number;
  timezone?: string;
}

export interface ReminderItem {
  id: string;
  title: string;
  date: string;
  time: string;
  venue: string;
  status: string;
  type: string;
  note?: string;
}

export interface OAuthProvidersStatus {
  google: { configured: boolean; clientId: string | null; message: string };
  apple: { configured: boolean; serviceId: string | null; message: string };
  phone: { configured: boolean; gateway: string; testOtp: string; message: string };
}

export interface EventChangeHistoryItem {
  id: string;
  event_id: string;
  actor_id: string;
  actor_name?: string;
  actor_role?: string;
  change_type: "critical" | "material" | "minor";
  summary: string;
  changed_fields?: Record<string, { old: any; new: any }>;
  created_at: string;
}

export interface EventUpdatePayload {
  title?: string;
  description?: string;
  sub_genre?: string;
  date?: string;
  time?: string;
  venue_id?: string;
  venue_name?: string;
  total_seats?: number;
  price_label?: string;
  seat_status?: "available" | "limited" | "sold_out";
  cause_percentage?: number;
  performer_percentage?: number;
  venue_percentage?: number;
  attendance_mode?: "seated" | "standing" | "mixed";
  seated_attendance?: number;
  reason?: string;
  standing_attendance?: number;
  mixed_capacity_limit?: number;
  image_url?: string;
  status?: string;
}

export interface VenueUpdatePayload {
  name?: string;
  venue_type?: string;
  address?: string;
  neighborhood?: string;
  city?: string;
  seated_capacity?: number;
  standing_capacity?: number;
  acoustic_specs?: Record<string, any>;
  pricing?: Record<string, any>;
  status?: string;
}

export interface FaqItem {
  id: string;
  category: string;
  roles: string[];
  question: string;
  answer: string;
  steps?: string[];
  links?: { label: string; url: string }[];
}

export interface HelpAgentResponse {
  source: "verified_faq" | "help_agent";
  matched_faq_id?: string;
  question?: string;
  answer: string;
  steps?: string[];
  links?: { label: string; url: string }[];
  category?: string;
  grounding_status?: string;
}

export type MunicipalDocumentStatus =
  | "Draft"
  | "Reviewed by organiser"
  | "Submitted"
  | "Acknowledged"
  | "Approved"
  | "Rejected";

export interface MunicipalIntimationDocument {
  id: string;
  causeId?: string | null;
  eventId?: string | null;
  venueId?: string | null;
  organiserId: string;
  title: string;
  status: MunicipalDocumentStatus;
  version: number;
  structuredData: Record<string, any>;
  renderedText: string;
  validationReport: {
    submission_ready: boolean;
    missing_fields: string[];
    contradictions: Array<{ code: string; message: string; [key: string]: any }>;
    warnings: string[];
    capacity_valid: boolean;
    recipient_complete: boolean;
    post_generation_validated?: boolean;
    post_generation_errors?: string[];
  };
  ragSources: Array<{
    document_id: string;
    document_title: string;
    issuing_authority?: string;
    section_id?: string;
    heading?: string;
    source_file?: string;
    document_status?: string;
    is_verified_official?: boolean;
    excerpt?: string;
    citation?: string;
    similarity_score?: number;
  }>;
  generationMode: string;
  modelUsed?: string | null;
  reviewedBy?: string | null;
  reviewedAt?: string | null;
  submittedAt?: string | null;
  statusHistory: Array<{
    version: number;
    status: string;
    actor_id?: string;
    actor_name?: string;
    timestamp: string;
    note?: string;
  }>;
  createdAt: string;
  updatedAt: string;
}

export type AgenticTaskStatus =
  | "SUBMITTED"
  | "PLANNING"
  | "AWAITING_APPROVAL"
  | "READY"
  | "RUNNING"
  | "VERIFYING"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED"
  | "PAUSED"
  | "REQUIRES_INPUT";

export interface AgenticTask {
  id: string;
  user_id: string;
  title: string;
  objective: string;
  instructions?: string | null;
  idempotency_key?: string | null;
  status: AgenticTaskStatus;
  current_step_index: number;
  retry_count: number;
  max_retries: number;
  context_json: Record<string, any>;
  plan_summary?: string | null;
  result_summary?: string | null;
  error_message?: string | null;
  execution_mode: string;
  created_at: string;
  updated_at: string;
  completed_at?: string | null;
}

export interface AgenticTaskStep {
  id: string;
  task_id: string;
  step_order: number;
  title: string;
  description: string;
  specialist_agent: string;
  action_category: string;
  tool_name?: string | null;
  depends_on_step_ids: string[];
  status: string;
  requires_approval: boolean;
  input_payload: Record<string, any>;
  output_payload?: Record<string, any> | null;
  error_message?: string | null;
  retry_count: number;
  started_at?: string | null;
  completed_at?: string | null;
  created_at: string;
}

export interface AgenticApproval {
  id: string;
  task_id: string;
  step_id: string;
  user_id: string;
  action_category: string;
  specialist_agent: string;
  title: string;
  reason: string;
  consequence: string;
  proposed_payload: Record<string, any>;
  status: "PENDING" | "APPROVED" | "REJECTED" | "CANCELLED";
  decision_note?: string | null;
  decided_by?: string | null;
  decided_at?: string | null;
  created_at: string;
}

export interface AgenticPolicy {
  id: string;
  user_id: string;
  name: string;
  description: string;
  scope: string;
  action_category: string;
  autonomy_level: "AUTO_ALLOW" | "REQUIRE_APPROVAL" | "DENY";
  requires_approval: boolean;
  conditions_json: Record<string, any>;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface AgenticAuditLog {
  id: string;
  task_id: string;
  step_id?: string | null;
  approval_id?: string | null;
  policy_id?: string | null;
  actor_id: string;
  actor_type: string;
  event_type: string;
  previous_status?: string | null;
  new_status?: string | null;
  message: string;
  metadata_json: Record<string, any>;
  created_at: string;
}

export interface AgenticTaskDetail {
  task: AgenticTask;
  steps: AgenticTaskStep[];
  approvals: AgenticApproval[];
  activity: AgenticAuditLog[];
}

export interface AgenticSchedule {
  id: string;
  user_id: string;
  task_id?: string | null;
  event_id?: string | null;
  title: string;
  city?: string | null;
  timezone: string;
  anchor_at: string;
  working_hours_start: number;
  working_hours_end: number;
  allow_outside_working_hours: boolean;
  status: string;
  clarification_question?: string | null;
  created_at: string;
  updated_at: string;
}

export interface AgenticScheduleItem {
  id: string;
  schedule_id: string;
  user_id: string;
  task_id?: string | null;
  step_id?: string | null;
  item_type: string;
  title: string;
  description?: string | null;
  offset_days?: number | null;
  scheduled_at: string;
  end_at?: string | null;
  priority: number;
  list_name?: string | null;
  calendar_name?: string | null;
  depends_on_item_ids: string[];
  internal_reminder_id?: string | null;
  target_adapter: "internal" | "calendar" | "reminders" | "both";
  sync_status:
    | "PLANNED"
    | "AWAITING_APPROVAL"
    | "APPROVED"
    | "ATTEMPTING"
    | "SYNCED"
    | "FAILED"
    | "CANCELLED"
    | "SKIPPED";
  external_calendar_id?: string | null;
  external_reminder_id?: string | null;
  idempotency_key?: string | null;
  approval_id?: string | null;
  retry_count: number;
  max_retries: number;
  last_error?: string | null;
  conflict_detected: boolean;
  conflict_details?: Record<string, any> | null;
  last_synced_at?: string | null;
}

export interface SchedulingWorkspaceResponse {
  integrationStatus: {
    ucg_connected: boolean;
    connected_devices: Array<{
      device_id: string;
      device_name: string;
      platform: string;
      last_seen_at: number;
    }>;
    test_dispatcher_attached?: boolean;
  };
  schedules: Array<{
    schedule: AgenticSchedule;
    items: AgenticScheduleItem[];
  }>;
}

export interface CommunicationAccount {
  id: string;
  user_id: string;
  provider: string;
  account_email: string;
  display_name?: string | null;
  scopes_json: string[];
  status: "CONNECTED" | "REVOKED" | "ERROR" | "EXPIRED";
  verified_at?: string | null;
  last_error?: string | null;
}

export interface CommunicationAttachmentMeta {
  attachment_id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  sha256_digest?: string;
}

export interface CommunicationMessage {
  id: string;
  thread_id: string;
  user_id: string;
  task_id?: string | null;
  direction: "OUTBOUND" | "INBOUND";
  recipient_email?: string | null;
  recipient_name?: string | null;
  recipient_type: string;
  subject: string;
  body_text: string;
  attachments_json?: CommunicationAttachmentMeta[];
  status:
    | "DRAFTED"
    | "AWAITING_APPROVAL"
    | "APPROVED"
    | "SENDING"
    | "SENT"
    | "REPLY_RECEIVED"
    | "FAILED"
    | "REJECTED"
    | "CANCELLED";
  provider_message_id?: string | null;
  provider_thread_id?: string | null;
  last_error?: string | null;
  classification?: string | null;
  response_summary?: string | null;
  sent_at?: string | null;
  created_at: string;
}

export interface CommunicationFollowup {
  id: string;
  thread_id: string;
  message_id: string;
  due_at: string;
  attempt_count: number;
  max_followups: number;
  status: "SCHEDULED" | "SENT" | "CANCELLED" | "ESCALATED" | "FAILED";
}

export interface CommsWorkspaceResponse {
  accounts: CommunicationAccount[];
  contacts: Array<{
    id: string;
    contact_type: string;
    name: string;
    email?: string | null;
    source: string;
    verification_status: string;
  }>;
  messages: CommunicationMessage[];
  followups: CommunicationFollowup[];
}

export interface CivicRequirementItem {
  name: string;
  applicability_status:
    | "confirmed"
    | "potentially_applicable"
    | "not_applicable"
    | "NEEDS_VERIFICATION"
    | "unknown";
  supporting_document?: string | null;
  source_excerpt?: string | null;
  source_date_or_version?: string | null;
  jurisdiction?: string | null;
  confidence: number;
  missing_information: string[];
  recommended_next_action: string;
}

export interface CivicAuthority {
  id: string;
  jurisdiction: string;
  authority_name: string;
  department?: string | null;
  geographic_coverage?: string | null;
  official_website?: string | null;
  verified_application_url?: string | null;
  official_contact_json: Record<string, any>;
  supported_submission_channels_json: string[];
  verification_source?: string | null;
  verification_status: "VERIFIED" | "PARTIALLY_VERIFIED" | "UNVERIFIED" | "STALE";
  created_at: string;
  updated_at: string;
}

export interface CivicPermissionCase {
  id: string;
  user_id: string;
  event_id?: string | null;
  task_id?: string | null;
  schedule_id?: string | null;
  title: string;
  city?: string | null;
  jurisdiction?: string | null;
  authority_id?: string | null;
  authority_name?: string | null;
  authority_email?: string | null;
  permission_type: string;
  status: string;
  submission_channel?: string | null;
  submission_reference?: string | null;
  requirements_json: CivicRequirementItem[];
  required_documents_json: Array<{ name: string; status: string; source_ref?: string | null }>;
  missing_information_json: string[];
  approval_evidence_json: Record<string, any>;
  application_data_json?: Record<string, any>;
  deadlines_json?: Record<string, any>;
  correspondence_refs_json?: Array<Record<string, any>>;
  document_ids_json?: string[];
  assessment_inputs_json?: Record<string, any>;
  last_status_note?: string | null;
  created_at: string;
  updated_at: string;
}

// ==========================================
// STAGE v3 VenueView Digital Twin Types (Task 22A / 22B)
// ==========================================

export type VenueViewAdmissionMode = "reserved_seating" | "general_admission" | "hybrid";
export type VenueViewLayoutStatus = "DRAFT" | "PUBLISHED" | "ARCHIVED";

export interface VenueViewBounds {
  width_m: number;
  depth_m: number;
  height_m: number;
}

export interface VenueViewPosition {
  x: number;
  y: number;
  z: number;
  rotation_deg?: number;
}

export interface VenueViewDimensions {
  width_m: number;
  depth_m: number;
  height_m?: number;
}

export interface VenueLayoutVersion {
  id: string;
  venue_id: string;
  owner_id?: string | null;
  version_number: number;
  name: string;
  admission_mode: VenueViewAdmissionMode;
  status: VenueViewLayoutStatus;
  coordinate_system: string;
  unit: string;
  calibration_status: string;
  origin_json: Record<string, number>;
  transform_json: Record<string, any>;
  bounds_json: VenueViewBounds;
  validated_capacity: number;
  published_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface VenueLevel {
  id: string;
  layout_version_id: string;
  name: string;
  level_index: number;
  elevation_m: number;
  bounds_json: Record<string, any>;
  created_at: string;
}

export interface VenueSection {
  id: string;
  layout_version_id: string;
  level_id?: string | null;
  name: string;
  code: string;
  admission_type: VenueViewAdmissionMode;
  capacity: number;
  pricing_tier?: string | null;
  default_price: string | number;
  is_accessible: boolean;
  position_json: VenueViewPosition;
  dimensions_json: VenueViewDimensions;
  display_order: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface VenueZone {
  id: string;
  layout_version_id: string;
  section_id: string;
  name: string;
  zone_type: string;
  capacity: number;
  area_sqm: number;
  position_json: VenueViewPosition;
  dimensions_json: VenueViewDimensions;
  is_accessible: boolean;
  is_active: boolean;
  created_at: string;
}

export interface VenueSeatingRow {
  id: string;
  layout_version_id: string;
  section_id: string;
  row_label: string;
  row_order: number;
  elevation_m: number;
  created_at: string;
}

export interface VenueSeat {
  id: string;
  layout_version_id: string;
  section_id: string;
  row_id: string;
  seat_label: string;
  seat_code: string;
  x_m: number;
  y_m: number;
  z_m: number;
  yaw_deg: number;
  pitch_deg: number;
  is_accessible: boolean;
  restricted_view: boolean;
  obstruction_note?: string | null;
  is_active: boolean;
  created_at: string;
}

export interface VenueSpatialFeature {
  id: string;
  layout_version_id: string;
  level_id?: string | null;
  feature_type: string;
  name: string;
  x_m: number;
  y_m: number;
  z_m: number;
  dimensions_json: VenueViewDimensions;
  metadata_json: Record<string, any>;
  created_at: string;
}

export interface VenueGeometryAsset {
  id: string;
  layout_version_id: string;
  asset_type: string;
  storage_uri: string;
  format: string;
  size_bytes: number;
  checksum_sha256: string;
  asset_version: string;
  metadata_json?: Record<string, any>;
  created_at: string;
}

export interface VenueSightline {
  id: string;
  layout_version_id: string;
  seat_id?: string | null;
  section_id?: string | null;
  eye_height_m: number;
  stage_focal_distance_m: number;
  visibility_score: number;
  obstruction_level: string;
  notes?: string | null;
  created_at: string;
}

export interface VenueViewerMeta {
  venue_id: string;
  venue_name?: string | null;
  venue_type?: string | null;
  city?: string | null;
  address?: string | null;
  is_outdoor: boolean;
}

export interface VenueLayoutDetail {
  layout: VenueLayoutVersion;
  assets: VenueGeometryAsset[];
  levels: VenueLevel[];
  sections: VenueSection[];
  zones: VenueZone[];
  rows: VenueSeatingRow[];
  seats: VenueSeat[];
  spatial_features: VenueSpatialFeature[];
}

export interface VenueCapacityReport {
  layout_version_id: string;
  is_valid: boolean;
  errors: string[];
  reserved_capacity: number;
  general_admission_capacity: number;
  total_capacity: number;
  sections: Array<{
    section_id: string;
    code: string;
    admission_type: VenueViewAdmissionMode;
    validated_capacity: number;
    active_seats: number;
    active_zones: number;
  }>;
  out_of_bounds_items?: Array<{ kind: string; id: string; label: string; x_m: number; z_m: number }>;
  missing_geometry_warnings?: string[];
  duplicate_seat_codes?: string[];
}

export type SeatDisplayStatus =
  | "available"
  | "held"
  | "booked"
  | "unavailable"
  | "restricted"
  | "selected_by_user";

export interface EventSectionInventoryItem {
  id: string;
  section_id: string;
  admission_type: VenueViewAdmissionMode;
  total_capacity: number;
  available_capacity: number;
  held_capacity: number;
  reserved_capacity: number;
  price_amount: number;
  is_bookable: boolean;
  status: string;
}

export interface EventSeatInventoryItem {
  id: string;
  seat_id: string;
  section_id: string;
  status: "available" | "held" | "reserved" | "blocked";
  display_status: SeatDisplayStatus;
  held_by_current_user: boolean;
  hold_id?: string | null;
  hold_expires_at?: string | null;
  price_amount: number;
  is_bookable: boolean;
  is_accessible: boolean;
  restricted_view: boolean;
  obstruction_note?: string | null;
}

export interface VenueViewHold {
  id: string;
  event_id: string;
  layout_version_id: string;
  user_id: string;
  section_id: string;
  admission_type: VenueViewAdmissionMode;
  seat_ids_json: string[];
  quantity: number;
  unit_price: string | number;
  total_amount: string | number;
  status: "active" | "confirmed" | "released" | "expired";
  idempotency_key?: string | null;
  booking_id?: string | null;
  expires_at: string;
  created_at: string;
  updated_at: string;
}

export interface EventVenueViewerData {
  event_id: string;
  event_model?: "model_1_commercial" | "model_2_open_talent" | "model_3_cause_driven" | string;
  has_venue_layout: boolean;
  layout: VenueLayoutVersion | null;
  assets?: VenueGeometryAsset[];
  levels: VenueLevel[];
  sections: VenueSection[];
  zones: VenueZone[];
  rows: VenueSeatingRow[];
  seats: VenueSeat[];
  spatial_features: VenueSpatialFeature[];
  sightlines?: VenueSightline[];
  venue_meta?: VenueViewerMeta;
  section_inventory: EventSectionInventoryItem[];
  seat_inventory: EventSeatInventoryItem[];
  my_holds: VenueViewHold[];
  pricing: {
    is_free_booking: boolean;
    unit_price: number;
    is_bookable: boolean;
    reason?: string | null;
    currency: string;
  };
}
