from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# Enums as literals (kept in sync with Postgres enums in 0001 + 0009)
# ---------------------------------------------------------------------------

Role = Literal["ADMIN", "TEACHER", "STAFF", "STUDENT"]
AccountStatus = Literal["PENDING", "ACTIVE", "SUSPENDED"]
DocStatus = Literal["PROCESSING", "ACTIVE", "ARCHIVED", "FAILED"]
FileType = Literal[
    "PDF",
    "IMAGE_JPG",
    "IMAGE_PNG",
    "IMAGE_WEBP",
    "IMAGE_TIFF",
    "IMAGE_BMP",
    "IMAGE_HEIC",
    "DOCX",
    "PPTX",
    "XLSX",
    "CSV",
    "TXT",
    "MD",
    "HTML",
    "JSON",
]
DocumentKind = Literal[
    "OFFICIAL_NOTICE",
    "EXAM_SCHEDULE",
    "CLASS_ROUTINE",
    "SYLLABUS_CURRICULUM",
    "FEE_POLICY",
    "SCHOLARSHIP_CIRCULAR",
    "ADMIN_SOP",
    "FORM_TEMPLATE",
    "PAST_PAPER",
    "LECTURE_NOTE",
    "LAB_MANUAL",
    "CAMPUS_GUIDE",
    "OTHER",
]
TrustLevel = Literal["OFFICIAL", "COMMUNITY"]
ReviewStatus = Literal["APPROVED", "PENDING_REVIEW", "REJECTED"]
ExtractionMode = Literal["standard", "accurate"]
UploadRole = Literal["ADMIN", "TEACHER", "STAFF", "STUDENT"]
AvailabilityStatus = Literal["AVAILABLE", "BUSY", "AWAY"]
NotificationKind = Literal[
    "GAP_REPORTED",
    "GAP_RESOLVED",
    "DM_RECEIVED",
    "NOTE_REVIEW_PENDING",
    "NOTE_REVIEWED",
    "FOLLOWED_UPLOAD",
]

SELF_SERVICE_ROLES: tuple[str, ...] = ("STUDENT", "TEACHER", "STAFF")


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

class RegisterRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=8, max_length=72)
    full_name: str = Field(min_length=2, max_length=150)
    university_id: str = Field(min_length=2, max_length=50)
    role: Role = "STUDENT"
    department_id: UUID | None = None
    batch_session: str | None = Field(default=None, max_length=30)
    current_semester: int | None = Field(default=None, ge=1, le=12)
    designation: str | None = Field(default=None, max_length=120)
    preferred_lang: Literal["bn", "en"] = "en"

    @field_validator("email")
    @classmethod
    def _email_shape(cls, v: str) -> str:
        v = v.strip().lower()
        if " " in v or v.count("@") != 1:
            raise ValueError("Enter a valid email address")
        local, _, domain = v.partition("@")
        if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
            raise ValueError("Enter a valid email address")
        return v

    @field_validator("role")
    @classmethod
    def _role_self_service(cls, v: str) -> str:
        if v not in SELF_SERVICE_ROLES:
            raise ValueError("Only STUDENT, TEACHER or STAFF can self-register")
        return v


class LoginRequest(BaseModel):
    email: str
    password: str

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.strip().lower()


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=72)
    new_password: str = Field(min_length=8, max_length=72)


class AdminResetPasswordRequest(BaseModel):
    new_password: str = Field(min_length=8, max_length=72)


class UserOut(BaseModel):
    id: UUID
    email: str
    full_name: str
    university_id: str
    role: Role
    status: AccountStatus
    department_id: UUID | None = None
    department_code: str | None = None
    department_name: str | None = None
    batch_session: str | None = None
    current_semester: int | None = None
    preferred_lang: Literal["bn", "en"] = "en"
    designation: str | None = None
    office_room: str | None = None
    consultation_hours: str | None = None
    availability_status: AvailabilityStatus = "AVAILABLE"
    courses_taught: list[str] = []
    bio: str | None = None
    created_at: datetime | None = None


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


# ---------------------------------------------------------------------------
# Taxonomy & Document Kinds
# ---------------------------------------------------------------------------

class CategoryOut(BaseModel):
    id: UUID
    parent_id: UUID | None = None
    slug: str
    name_en: str
    name_bn: str
    description_en: str | None = None
    description_bn: str | None = None
    allowed_upload_roles: list[str] = []
    is_active: bool = True
    display_order: int = 0
    children: list["CategoryOut"] = []


class DepartmentOut(BaseModel):
    id: UUID
    code: str
    name_en: str
    name_bn: str
    is_academic: bool


class DocumentKindOut(BaseModel):
    id: DocumentKind
    name_en: str
    name_bn: str
    description: str


class CategoryCreate(BaseModel):
    parent_id: UUID | None = None
    slug: str = Field(
        min_length=2,
        max_length=100,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    )
    name_en: str = Field(min_length=2, max_length=120)
    name_bn: str = Field(min_length=1, max_length=120)
    description_en: str | None = Field(default=None, max_length=1000)
    description_bn: str | None = Field(default=None, max_length=1000)
    allowed_upload_roles: list[UploadRole] = Field(
        default_factory=lambda: ["ADMIN", "TEACHER", "STAFF"]
    )
    display_order: int = 0
    is_active: bool = True

    @field_validator("slug", mode="before")
    @classmethod
    def _slug(cls, v: Any) -> Any:
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("name_en", "name_bn", mode="before")
    @classmethod
    def _names(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v

    @field_validator("allowed_upload_roles")
    @classmethod
    def _roles_unique(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))


class CategoryUpdate(BaseModel):
    parent_id: UUID | None = None
    slug: str | None = Field(
        default=None,
        min_length=2,
        max_length=100,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    )
    name_en: str | None = Field(default=None, min_length=2, max_length=120)
    name_bn: str | None = Field(default=None, min_length=1, max_length=120)
    description_en: str | None = Field(default=None, max_length=1000)
    description_bn: str | None = Field(default=None, max_length=1000)
    allowed_upload_roles: list[UploadRole] | None = None
    display_order: int | None = None
    is_active: bool | None = None

    @field_validator("slug", mode="before")
    @classmethod
    def _slug(cls, v: Any) -> Any:
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("name_en", "name_bn", mode="before")
    @classmethod
    def _names(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v

    @field_validator("allowed_upload_roles")
    @classmethod
    def _roles_unique(cls, v: list[str] | None) -> list[str] | None:
        return list(dict.fromkeys(v)) if v is not None else None


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------

class DocumentOut(BaseModel):
    id: UUID
    title_en: str
    title_bn: str | None = None
    category_id: UUID
    category_slug: str | None = None
    category_name_en: str | None = None
    department_id: UUID | None = None
    department_code: str | None = None
    uploaded_by: UUID | None = None
    uploader_name: str | None = None
    uploader_role: Role
    file_type: FileType
    file_size_bytes: int | None = None
    page_count: int = 1
    chunk_count: int = 0
    target_batch: str = "ALL"
    target_semester: int | None = None
    course_code: str | None = None
    document_kind: DocumentKind = "OTHER"
    trust_level: TrustLevel = "OFFICIAL"
    review_status: ReviewStatus = "APPROVED"
    extraction_mode: ExtractionMode = "standard"
    tags: list[str] = []
    status: DocStatus
    effective_from: date | None = None
    expires_at: date | None = None
    created_at: datetime | None = None
    ingest_error: str | None = None
    review_note: str | None = None
    ocr_metadata: dict[str, Any] = {}


class DocumentUploadOut(BaseModel):
    document: DocumentOut
    job_id: UUID
    message: str = "Upload accepted. Extraction runs in the background."


class DocumentAnalyzeOut(BaseModel):
    title_en: str
    title_bn: str | None = None
    category_id: str | None = None
    document_kind: DocumentKind = "OTHER"
    department_id: str | None = None
    course_code: str | None = None
    target_batch: str = "ALL"
    target_semester: int | None = None
    effective_from: str | None = None
    expires_at: str | None = None
    tags: list[str] = []
    recommended_extraction_mode: ExtractionMode = "standard"
    detected_file_type: FileType
    source: Literal["ai", "heuristic"] = "heuristic"
    summary: str = ""


class JobOut(BaseModel):
    id: UUID
    document_id: UUID
    status: Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED"]
    stage: str | None = None
    progress: int = 0
    attempts: int = 0
    error: str | None = None


class DocumentStatusOut(BaseModel):
    document: DocumentOut
    job: JobOut | None = None


class DocumentUpdate(BaseModel):
    title_en: str | None = Field(default=None, min_length=2, max_length=300)
    title_bn: str | None = Field(default=None, max_length=300)
    category_id: UUID | None = None
    department_id: UUID | None = None
    document_kind: DocumentKind | None = None
    target_batch: str | None = Field(default=None, min_length=1, max_length=50)
    target_semester: int | None = Field(default=None, ge=1, le=12)
    course_code: str | None = Field(default=None, max_length=30)
    effective_from: date | None = None
    expires_at: date | None = None
    tags: list[str] | None = Field(default=None, max_length=10)


class DocumentModerationRequest(BaseModel):
    decision: Literal["APPROVED", "REJECTED"]
    review_note: str | None = Field(default=None, max_length=500)


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------

class ApprovalRequest(BaseModel):
    role: Literal["TEACHER", "STAFF", "STUDENT"] | None = None
    department_id: UUID | None = None


class GapUpdateRequest(BaseModel):
    status: Literal["OPEN", "RESOLVED_BY_UPLOAD", "DISMISSED"]
    resolved_by_doc_id: UUID | None = None


class AdminUserOut(UserOut):
    document_count: int = 0


class MessageOut(BaseModel):
    message: str


# ---------------------------------------------------------------------------
# Chat & Models
# ---------------------------------------------------------------------------

class ModelSpecOut(BaseModel):
    id: str
    label: str
    short_label: str
    description: str
    badge: str
    tier: str
    supports_vision: bool = False
    is_default: bool = False


class ModelsCatalogOut(BaseModel):
    provider: str = "tokenharbor"
    available: bool = False
    default_model: str
    models: list[ModelSpecOut]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: UUID | None = None
    category_ids: list[UUID] = Field(default_factory=list, max_length=8)
    department_id: UUID | None = None
    uploader_id: UUID | None = None
    document_kinds: list[DocumentKind] = Field(default_factory=list, max_length=6)
    include_community: bool = True
    lang: Literal["auto", "bn", "en"] = "auto"
    model: str | None = Field(default=None, max_length=120)

    @field_validator("message")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty")
        return cleaned


class CitationOut(BaseModel):
    index: int
    chunk_id: UUID
    document_id: UUID
    title_en: str
    title_bn: str | None = None
    page_number: int
    section_title: str | None = None
    snippet: str
    file_url: str
    file_type: str
    score: float = 0.0
    effective_from: str | None = None
    document_kind: str | None = None
    trust_level: str | None = None
    uploader_role: str | None = None


class ChatAnswerOut(BaseModel):
    message_id: UUID
    session_id: UUID
    answer: str
    citations: list[CitationOut] = []
    language: Literal["bn", "en", "banglish"] = "en"
    verdict: str = "grounded"
    provider: str | None = None
    model: str | None = None
    latency_ms: int = 0
    cached: bool = False


class ChatMessageOut(BaseModel):
    id: UUID
    sender: Literal["USER", "ASSISTANT"]
    content: str
    detected_language: str = "en"
    verdict: str | None = None
    provider: str | None = None
    model_used: str | None = None
    top_score: float | None = None
    cached: bool = False
    latency_ms: int | None = None
    created_at: datetime | None = None
    citations: list[CitationOut] = []


class ChatSessionOut(BaseModel):
    id: UUID
    title: str
    selected_category_ids: list[UUID] = []
    scoped_department_id: UUID | None = None
    scoped_uploader_id: UUID | None = None
    selected_document_kinds: list[DocumentKind] = []
    include_community: bool = True
    selected_model: str = "deepseek-v4.1-flash:free"
    lang: str = "auto"
    created_at: datetime | None = None
    updated_at: datetime | None = None
    message_count: int = 0


class ChatSessionDetail(ChatSessionOut):
    messages: list[ChatMessageOut] = []


# ---------------------------------------------------------------------------
# Notifications & Open Gaps
# ---------------------------------------------------------------------------

class NotificationOut(BaseModel):
    id: UUID
    user_id: UUID
    kind: NotificationKind
    title: str
    body: str
    link_url: str | None = None
    entity_type: str | None = None
    entity_id: UUID | None = None
    is_read: bool = False
    created_at: datetime | None = None


class UnreadCountsOut(BaseModel):
    unread_notifications: int = 0
    unread_messages: int = 0
    total: int = 0


class OpenGapOut(BaseModel):
    id: UUID
    raw_query: str
    translated_query_en: str | None = None
    detected_language: str = "en"
    category_id: UUID | None = None
    category_name: str | None = None
    department_id: UUID | None = None
    department_code: str | None = None
    watcher_count: int = 1
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# Faculty & Staff Directory
# ---------------------------------------------------------------------------

class DirectoryPersonOut(BaseModel):
    id: UUID
    full_name: str
    email: str
    university_id: str
    role: Role
    department_id: UUID | None = None
    department_code: str | None = None
    department_name: str | None = None
    designation: str | None = None
    office_room: str | None = None
    consultation_hours: str | None = None
    availability_status: AvailabilityStatus = "AVAILABLE"
    courses_taught: list[str] = []
    bio: str | None = None
    document_count: int = 0
    follower_count: int = 0
    is_following: bool = False
    can_message: bool = True


class DirectoryProfileDetailOut(BaseModel):
    profile: DirectoryPersonOut
    documents: list[DocumentOut] = []
    kind_counts: dict[str, int] = {}


class ProfileUpdateRequest(BaseModel):
    designation: str | None = Field(default=None, max_length=120)
    office_room: str | None = Field(default=None, max_length=80)
    consultation_hours: str | None = Field(default=None, max_length=160)
    availability_status: AvailabilityStatus | None = None
    courses_taught: list[str] | None = Field(default=None, max_length=20)
    bio: str | None = Field(default=None, max_length=1000)


class FollowStatusOut(BaseModel):
    target_user_id: UUID
    is_following: bool
    follower_count: int


# ---------------------------------------------------------------------------
# Direct Messaging
# ---------------------------------------------------------------------------

class DMParticipantOut(BaseModel):
    id: UUID
    full_name: str
    email: str
    role: Role
    department_code: str | None = None
    designation: str | None = None
    office_room: str | None = None
    availability_status: AvailabilityStatus = "AVAILABLE"


class DMConversationCreateRequest(BaseModel):
    recipient_id: UUID


class DMConversationOut(BaseModel):
    id: UUID
    other_user: DMParticipantOut
    last_message_at: datetime | None = None
    last_message_preview: str | None = None
    unread_count: int = 0
    created_at: datetime | None = None


class DMMessageOut(BaseModel):
    id: UUID
    conversation_id: UUID
    sender_id: UUID
    sender_name: str
    sender_role: Role
    body: str = ""
    attachment_name: str | None = None
    attachment_type: str | None = None
    attachment_size_bytes: int | None = None
    has_attachment: bool = False
    published_doc_id: UUID | None = None
    read_at: datetime | None = None
    created_at: datetime | None = None


class DMPublishOut(BaseModel):
    message_id: UUID
    document: DocumentOut
    job_id: UUID
    message: str = "Attachment published to the university archive and queued for indexing."


def as_public_dict(row: Any) -> dict[str, Any]:
    """asyncpg.Record -> plain dict with JSON-safe values."""
    return dict(row)
