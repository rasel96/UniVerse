export type Role = "ADMIN" | "TEACHER" | "STAFF" | "STUDENT";
export type AccountStatus = "PENDING" | "ACTIVE" | "SUSPENDED";
export type DocStatus = "PROCESSING" | "ACTIVE" | "ARCHIVED" | "FAILED";
export type TrustLevel = "OFFICIAL" | "COMMUNITY";
export type ReviewStatus = "APPROVED" | "PENDING_REVIEW" | "REJECTED";
export type ExtractionMode = "standard" | "accurate";
export type AvailabilityStatus = "AVAILABLE" | "BUSY" | "AWAY";
export type NotificationKind =
  | "GAP_REPORTED"
  | "GAP_RESOLVED"
  | "DM_RECEIVED"
  | "NOTE_REVIEW_PENDING"
  | "NOTE_REVIEWED"
  | "FOLLOWED_UPLOAD";

export type FileType =
  | "PDF"
  | "IMAGE_JPG"
  | "IMAGE_PNG"
  | "IMAGE_WEBP"
  | "IMAGE_TIFF"
  | "IMAGE_BMP"
  | "IMAGE_HEIC"
  | "DOCX"
  | "PPTX"
  | "XLSX"
  | "CSV"
  | "TXT"
  | "MD"
  | "HTML"
  | "JSON";

export type DocumentKind =
  | "OFFICIAL_NOTICE"
  | "EXAM_SCHEDULE"
  | "CLASS_ROUTINE"
  | "SYLLABUS_CURRICULUM"
  | "FEE_POLICY"
  | "SCHOLARSHIP_CIRCULAR"
  | "ADMIN_SOP"
  | "FORM_TEMPLATE"
  | "PAST_PAPER"
  | "LECTURE_NOTE"
  | "LAB_MANUAL"
  | "CAMPUS_GUIDE"
  | "OTHER";

export interface User {
  id: string;
  email: string;
  full_name: string;
  university_id: string;
  role: Role;
  status: AccountStatus;
  department_id: string | null;
  department_code: string | null;
  department_name?: string | null;
  batch_session: string | null;
  current_semester: number | null;
  preferred_lang: "bn" | "en";
  designation?: string | null;
  office_room?: string | null;
  consultation_hours?: string | null;
  availability_status?: AvailabilityStatus;
  courses_taught?: string[];
  bio?: string | null;
}

export interface Category {
  id: string;
  parent_id: string | null;
  slug: string;
  name_en: string;
  name_bn: string;
  description_en: string | null;
  description_bn: string | null;
  allowed_upload_roles: string[];
  is_active: boolean;
  display_order: number;
  children: Category[];
}

export interface Department {
  id: string;
  code: string;
  name_en: string;
  name_bn: string;
  is_academic: boolean;
}

export interface DocumentKindItem {
  id: DocumentKind;
  name_en: string;
  name_bn: string;
  description: string;
}

export interface SubjectItem {
  code: string;
  name: string;
  department_code: string | null;
}

export interface OcrPageReport {
  page: number;
  method: string;
  confidence: number;
  chars: number;
  warnings?: string[];
}

export interface DocumentRow {
  id: string;
  title_en: string;
  title_bn: string | null;
  category_id: string;
  category_slug: string | null;
  category_name_en: string | null;
  department_id: string | null;
  department_code: string | null;
  uploaded_by: string | null;
  uploader_name: string | null;
  uploader_role: Role;
  file_type: FileType;
  file_size_bytes: number | null;
  page_count: number;
  chunk_count: number;
  target_batch: string;
  target_semester: number | null;
  course_code: string | null;
  document_kind: DocumentKind;
  trust_level: TrustLevel;
  review_status: ReviewStatus;
  extraction_mode: ExtractionMode;
  tags: string[];
  status: DocStatus;
  effective_from: string | null;
  expires_at: string | null;
  created_at: string | null;
  ingest_error: string | null;
  review_note: string | null;
  ocr_metadata?: {
    pages?: number;
    visual_pages?: number;
    extraction_mode?: string;
    engines?: string[];
    vision_pages?: number[];
    low_confidence_pages?: number[];
    page_reports?: OcrPageReport[];
  };
}

export interface IngestJob {
  id: string;
  document_id: string;
  status: "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED";
  stage: string | null;
  progress: number;
  attempts: number;
  error: string | null;
}

export interface DocumentUploadOut {
  document: DocumentRow;
  job_id: string;
  message: string;
}

export interface DocumentAnalyzeResult {
  title_en: string;
  title_bn: string | null;
  category_id: string | null;
  document_kind: DocumentKind;
  department_id: string | null;
  course_code: string | null;
  target_batch: string;
  target_semester: number | null;
  effective_from: string | null;
  expires_at: string | null;
  tags: string[];
  recommended_extraction_mode: ExtractionMode;
  detected_file_type: FileType;
  source: "ai" | "heuristic";
  summary: string;
}

export interface DocumentStatusOut {
  document: DocumentRow;
  job: IngestJob | null;
}

export interface Health {
  status: "ok" | "degraded";
  env: string;
  database: "up" | "down";
  database_error: string | null;
  embedding_model: string;
  embedding_backend?: string;
  rerank_enabled: boolean;
  worker_enabled?: boolean;
  llm?: {
    provider?: string;
    configured?: boolean;
    available?: boolean;
    default_model?: string;
    vision_model?: string;
    models?: string[];
  };
  version: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}

// ---------------------------------------------------------------------------
// Chat & TokenHarbor Models
// ---------------------------------------------------------------------------

export interface ModelSpec {
  id: string;
  label: string;
  short_label: string;
  description: string;
  badge: string;
  tier: "free" | "balanced" | "flagship" | string;
  supports_vision: boolean;
  is_default: boolean;
}

export interface ModelsCatalog {
  provider: string;
  available: boolean;
  default_model: string;
  models: ModelSpec[];
}

export type ChatLanguage = "auto" | "bn" | "en";
export type ChatVerdict =
  | "grounded"
  | "weak"
  | "no_evidence"
  | "cached"
  | "conversational"
  | "extractive";

export interface Citation {
  index: number;
  chunk_id: string;
  document_id: string;
  title_en: string;
  title_bn: string | null;
  page_number: number;
  section_title: string | null;
  snippet: string;
  file_url: string;
  file_type: string;
  score: number;
  effective_from?: string | null;
  document_kind?: string | null;
  trust_level?: TrustLevel | null;
  uploader_role?: Role | null;
}

export interface ChatSession {
  id: string;
  title: string;
  selected_category_ids: string[];
  scoped_department_id: string | null;
  scoped_uploader_id?: string | null;
  selected_document_kinds?: DocumentKind[];
  include_community?: boolean;
  selected_model: string;
  lang: string;
  created_at: string | null;
  updated_at: string | null;
  message_count: number;
}

export interface ChatMessage {
  id: string;
  sender: "USER" | "ASSISTANT";
  content: string;
  detected_language: string;
  verdict: string | null;
  provider: string | null;
  model_used: string | null;
  top_score?: number | null;
  cached: boolean;
  latency_ms: number | null;
  created_at: string | null;
  citations: Citation[];
}

export interface ChatSessionDetail extends ChatSession {
  messages: ChatMessage[];
}

export interface ChatMeta {
  session_id: string;
  language: string;
  verdict: string;
  top_score: number;
  model?: string | null;
  citations: Citation[];
  cached: boolean;
}

export interface ChatDone {
  message_id: string;
  session_id: string;
  verdict: string;
  provider: string | null;
  model: string | null;
  latency_ms: number;
  cached: boolean;
  language: string;
  citations: Citation[];
}

// ---------------------------------------------------------------------------
// Admin
// ---------------------------------------------------------------------------

export interface AdminUser extends User {
  document_count: number;
}

export interface KnowledgeGap {
  id: string;
  raw_query: string;
  normalized_query: string;
  translated_query_en: string | null;
  detected_language: string;
  status: "OPEN" | "RESOLVED_BY_UPLOAD" | "DISMISSED";
  resolved_by_doc_id?: string | null;
  resolved_doc_title?: string | null;
  asker_name?: string | null;
  watcher_count?: number;
  created_at: string | null;
  category_slug: string | null;
  category_name: string | null;
  department_code: string | null;
}

export interface OpenGapItem {
  id: string;
  raw_query: string;
  translated_query_en: string | null;
  detected_language: string;
  category_id: string | null;
  category_name: string | null;
  department_id: string | null;
  department_code: string | null;
  watcher_count: number;
  created_at: string | null;
}

export interface AdminStats {
  active_documents: number;
  processing_documents: number;
  failed_documents: number;
  pending_reviews: number;
  chunks: number;
  active_users: number;
  pending_users: number;
  open_gaps: number;
  messages: number;
  embedding_quality?: string | null;
}

// ---------------------------------------------------------------------------
// Notifications, Faculty/Staff Directory & Direct Messaging
// ---------------------------------------------------------------------------

export interface NotificationItem {
  id: string;
  user_id: string;
  kind: NotificationKind;
  title: string;
  body: string;
  link_url: string | null;
  entity_type: string | null;
  entity_id: string | null;
  is_read: boolean;
  created_at: string | null;
}

export interface UnreadCounts {
  unread_notifications: number;
  unread_messages: number;
  total: number;
}

export interface DirectoryPerson {
  id: string;
  full_name: string;
  email: string;
  university_id: string;
  role: Role;
  department_id: string | null;
  department_code: string | null;
  department_name: string | null;
  designation: string | null;
  office_room: string | null;
  consultation_hours: string | null;
  availability_status: AvailabilityStatus;
  courses_taught: string[];
  bio: string | null;
  document_count: number;
  follower_count: number;
  is_following: boolean;
  can_message: boolean;
}

export interface DirectoryProfileDetail {
  profile: DirectoryPerson;
  documents: DocumentRow[];
  kind_counts: Record<string, number>;
}

export interface FollowStatus {
  target_user_id: string;
  is_following: boolean;
  follower_count: number;
}

export interface DMParticipant {
  id: string;
  full_name: string;
  email: string;
  role: Role;
  department_code: string | null;
  designation: string | null;
  office_room: string | null;
  availability_status: AvailabilityStatus;
}

export interface DMConversation {
  id: string;
  other_user: DMParticipant;
  last_message_at: string | null;
  last_message_preview: string | null;
  unread_count: number;
  created_at: string | null;
}

export interface DMMessage {
  id: string;
  conversation_id: string;
  sender_id: string;
  sender_name: string;
  sender_role: Role;
  body: string;
  attachment_name: string | null;
  attachment_type: string | null;
  attachment_size_bytes: number | null;
  has_attachment: boolean;
  published_doc_id: string | null;
  read_at: string | null;
  created_at: string | null;
}

export interface DMPublishResult {
  message_id: string;
  document: DocumentRow;
  job_id: string;
  message: string;
}
