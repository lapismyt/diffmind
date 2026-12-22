import re
from datetime import time
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    HttpUrl,
    SecretStr,
    field_validator,
)


class ErrorResponse(BaseModel):
    detail: str


class StatusResponse(BaseModel):
    ok: bool
    error: ErrorResponse | None = None


class FeaturesOut(BaseModel):
    telegram_enabled: bool
    ai_enabled: bool
    password_reset_enabled: bool
    semantic_search_enabled: bool = False


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    timezone: str | None = None
    tg_id: int | None = None
    email_verified: bool = True
    totp_enabled: bool = False


class UpdateUserRequest(BaseModel):
    timezone: str = Field(min_length=1, max_length=64)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        candidate = value.strip()
        try:
            ZoneInfo(candidate)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Unknown time zone") from exc
        return candidate


NotificationMode = Literal["instant", "daily_digest", "weekly_digest"]


class NotificationSettingsOut(BaseModel):
    mode: NotificationMode
    digest_hour: int
    digest_weekday: int
    quiet_hours_start: str | None = None
    quiet_hours_end: str | None = None
    timezone: str


class NotificationSettingsUpdate(BaseModel):
    mode: NotificationMode | None = None
    digest_hour: int | None = Field(default=None, ge=0, le=23)
    digest_weekday: int | None = Field(default=None, ge=0, le=6)
    quiet_hours_start: time | None = None
    quiet_hours_end: time | None = None


class SessionOut(BaseModel):
    id: str
    created_at: str
    last_used_at: str | None = None
    expires_at: str
    user_agent: str | None = None
    ip_address: str | None = None
    is_current: bool = False


class InternalPageNotificationUpdate(BaseModel):
    notify_enabled: bool


class DeleteAccountRequest(BaseModel):
    password: SecretStr


TagColor = Literal[
    "slate",
    "blue",
    "green",
    "amber",
    "red",
    "purple",
    "pink",
    "teal",
]

MAX_TAGS_PER_PAGE = 10


def _clean_tag_name(value: str) -> str:
    name = value.strip()
    if not name:
        raise ValueError("Tag name cannot be empty")
    return name


def _clean_tag_ids(values: list[int]) -> list[int]:
    cleaned: list[int] = []
    for value in values:
        if value <= 0:
            raise ValueError("Tag IDs must be positive")
        if value not in cleaned:
            cleaned.append(value)
    if len(cleaned) > MAX_TAGS_PER_PAGE:
        raise ValueError(f"At most {MAX_TAGS_PER_PAGE} tags are allowed per page")
    return cleaned


class TagCreate(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    color: TagColor = "blue"

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _clean_tag_name(value)


class TagUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=32)
    color: TagColor | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        return _clean_tag_name(value) if value is not None else None


class TagBrief(BaseModel):
    id: int
    name: str
    color: str


class TagOut(TagBrief):
    page_count: int = 0


MAX_FOLDERS_PER_USER = 50


def _clean_folder_name(value: str) -> str:
    name = value.strip()
    if not name:
        raise ValueError("Folder name cannot be empty")
    return name


class FolderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _clean_folder_name(value)


class FolderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        return _clean_folder_name(value) if value is not None else None


class FolderBrief(BaseModel):
    id: int
    name: str


class FolderOut(FolderBrief):
    page_count: int = 0


class RegisterRequest(BaseModel):
    email: EmailStr
    password: SecretStr = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: SecretStr


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=16, max_length=512)


class ResendVerificationRequest(BaseModel):
    email: EmailStr


class EmailVerificationResponse(BaseModel):
    verified: bool = True


class EmailResendResponse(BaseModel):
    accepted: bool = True


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class TwoFactorChallengeResponse(BaseModel):
    two_factor_required: bool = True
    challenge_token: str
    expires_in: int


class TwoFactorLoginRequest(BaseModel):
    challenge_token: str = Field(min_length=16, max_length=2048)
    code: SecretStr = Field(min_length=6, max_length=32)


class TwoFactorSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class TwoFactorCodeRequest(BaseModel):
    code: SecretStr = Field(min_length=6, max_length=32)


class TwoFactorEnableResponse(BaseModel):
    enabled: bool = True
    recovery_codes: list[str]


class TwoFactorDisableRequest(BaseModel):
    password: SecretStr
    code: SecretStr = Field(min_length=6, max_length=32)


class RecoveryCodesResponse(BaseModel):
    recovery_codes: list[str]


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=16, max_length=512)
    new_password: SecretStr = Field(min_length=8, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: SecretStr
    new_password: SecretStr = Field(min_length=8, max_length=128)


class PasswordActionResponse(BaseModel):
    accepted: bool = True


class PasswordResetResponse(BaseModel):
    reset: bool = True


MAX_IGNORE_PATTERNS = 20
MAX_IGNORE_PATTERN_LENGTH = 200


def _clean_ignore_patterns(patterns: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in patterns:
        pattern = raw.strip()
        if not pattern:
            continue
        if len(pattern) > MAX_IGNORE_PATTERN_LENGTH:
            raise ValueError(
                f"Ignore pattern is longer than {MAX_IGNORE_PATTERN_LENGTH} characters"
            )
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"Invalid ignore regex '{pattern}': {exc}") from exc
        if pattern not in cleaned:
            cleaned.append(pattern)
    if len(cleaned) > MAX_IGNORE_PATTERNS:
        raise ValueError(f"At most {MAX_IGNORE_PATTERNS} ignore patterns are allowed")
    return cleaned


def _clean_display_name(value: str | None) -> str | None:
    if value is None:
        return None
    name = value.strip()
    return name or None


class PageCreate(BaseModel):
    url: HttpUrl
    display_name: str | None = Field(default=None, max_length=200)
    selector: str | None = Field(default=None, max_length=512)
    ignore_patterns: list[str] = Field(default_factory=list)
    tag_ids: list[int] = Field(default_factory=list)
    folder_id: int | None = Field(default=None, ge=1)
    interval_seconds: int = Field(default=3600, ge=60, le=604800)
    notify_enabled: bool = True

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str | None) -> str | None:
        return _clean_display_name(value)

    @field_validator("ignore_patterns")
    @classmethod
    def validate_ignore_patterns(cls, value: list[str]) -> list[str]:
        return _clean_ignore_patterns(value)

    @field_validator("tag_ids")
    @classmethod
    def validate_tag_ids(cls, value: list[int]) -> list[int]:
        return _clean_tag_ids(value)


class PageUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=200)
    selector: str | None = Field(default=None, max_length=512)
    ignore_patterns: list[str] | None = None
    tag_ids: list[int] | None = None
    folder_id: int | None = Field(default=None, ge=1)
    interval_seconds: int | None = Field(default=None, ge=60, le=604800)
    is_active: bool | None = None
    notify_enabled: bool | None = None

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, value: str | None) -> str | None:
        return _clean_display_name(value)

    @field_validator("ignore_patterns")
    @classmethod
    def validate_ignore_patterns(cls, value: list[str] | None) -> list[str] | None:
        return _clean_ignore_patterns(value) if value is not None else None

    @field_validator("tag_ids")
    @classmethod
    def validate_tag_ids(cls, value: list[int] | None) -> list[int] | None:
        return _clean_tag_ids(value) if value is not None else None


class PageOut(BaseModel):
    id: int
    url: str
    title: str | None = None
    display_name: str | None = None
    selector: str | None = None
    ignore_patterns: list[str] = Field(default_factory=list)
    tags: list[TagBrief] = Field(default_factory=list)
    folder: FolderBrief | None = None
    interval_seconds: int
    is_active: bool
    notify_enabled: bool = True
    next_check_at: str | None = None
    last_checked_at: str | None = None
    last_status: str | None = None
    last_error: str | None = None
    created_at: str | None = None
    last_change_at: str | None = None
    baseline_reset_pending: bool = False


MAX_BULK_PAGES = 200
BulkAction = Literal[
    "pause",
    "resume",
    "mute",
    "unmute",
    "move_folder",
    "add_tags",
    "remove_tags",
    "delete",
]


class PageBulkRequest(BaseModel):
    page_ids: list[int] = Field(min_length=1, max_length=MAX_BULK_PAGES)
    action: BulkAction
    folder_id: int | None = Field(default=None, ge=1)
    tag_ids: list[int] = Field(default_factory=list)

    @field_validator("page_ids")
    @classmethod
    def validate_page_ids(cls, values: list[int]) -> list[int]:
        cleaned: list[int] = []
        for value in values:
            if value <= 0:
                raise ValueError("Page IDs must be positive")
            if value not in cleaned:
                cleaned.append(value)
        return cleaned

    @field_validator("tag_ids")
    @classmethod
    def validate_tag_ids(cls, value: list[int]) -> list[int]:
        return _clean_tag_ids(value)


class PageBulkResponse(BaseModel):
    updated: int = 0
    deleted: int = 0


class CheckQueuedResponse(BaseModel):
    queued: bool = True


class ChangeListItem(BaseModel):
    id: int
    page_id: int
    created_at: str
    summary: str | None = None
    notified_at: str | None = None
    diff_length: int = 0


class ChangePage(BaseModel):
    items: list[ChangeListItem]
    next_cursor: str | None = None


class ChangeOut(BaseModel):
    id: int
    page_id: int
    created_at: str
    diff: str
    summary: str | None = None
    notified_at: str | None = None


class SummarizeResponse(BaseModel):
    summary: str


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class AskResponse(BaseModel):
    answer: str


class TelegramLinkResponse(BaseModel):
    code: str
    deep_link: str
    expires_at: str


class TelegramStatusResponse(BaseModel):
    linked: bool
    tg_id: int | None = None


class InternalLinkRequest(BaseModel):
    code: str
    tg_id: int


class InternalAskRequest(BaseModel):
    page_id: int
    question: str = Field(min_length=1, max_length=2000)
