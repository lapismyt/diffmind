export interface User {
  id: number;
  email: string;
  timezone: string | null;
  tg_id: number | null;
  email_verified: boolean;
  totp_enabled: boolean;
}

export interface TwoFactorChallenge {
  two_factor_required: true;
  challenge_token: string;
  expires_in: number;
}

export interface Session {
  id: string;
  created_at: string;
  last_used_at: string | null;
  expires_at: string;
  user_agent: string | null;
  ip_address: string | null;
  is_current: boolean;
}

export type NotificationMode = "instant" | "daily_digest" | "weekly_digest";

export interface NotificationSettings {
  mode: NotificationMode;
  digest_hour: number;
  digest_weekday: number;
  quiet_hours_start: string | null;
  quiet_hours_end: string | null;
  timezone: string;
  email_notifications_enabled: boolean;
  webhook_url: string | null;
  webhook_secret: string | null;
}

export interface TrustedDevice {
  id: number;
  user_agent: string | null;
  ip_address: string | null;
  created_at: string;
  last_used_at: string | null;
  expires_at: string;
}

export interface AuditEvent {
  id: number;
  event: string;
  created_at: string;
  ip_address: string | null;
  user_agent: string | null;
  details: Record<string, unknown>;
}

export interface AlertCondition {
  mode: "contains" | "not_contains" | "regex";
  value: string;
}

export interface PageImportSkipped {
  url: string;
  reason: string;
}

export interface PageImportResponse {
  created: Page[];
  skipped: PageImportSkipped[];
}

export interface PagePreviewResponse {
  final_url: string;
  title: string;
  content: string;
  content_length: number;
  truncated: boolean;
}

export const TAG_COLORS = [
  "slate",
  "blue",
  "green",
  "amber",
  "red",
  "purple",
  "pink",
  "teal",
] as const;

export type TagColor = (typeof TAG_COLORS)[number];

export interface TagRef {
  id: number;
  name: string;
  color: TagColor;
}

export interface Tag extends TagRef {
  page_count: number;
}

export interface FolderRef {
  id: number;
  name: string;
}

export interface Folder extends FolderRef {
  page_count: number;
}

export interface Page {
  id: number;
  url: string;
  title: string | null;
  display_name: string | null;
  selector: string | null;
  wait_for_selector: string | null;
  wait_after_load_ms: number;
  scroll_page: boolean;
  ignore_patterns: string[];
  tags: TagRef[];
  folder: FolderRef | null;
  interval_seconds: number;
  is_active: boolean;
  notify_enabled: boolean;
  alert_condition: AlertCondition | null;
  next_check_at: string | null;
  last_checked_at: string | null;
  last_status: string | null;
  last_error: string | null;
  created_at: string | null;
  last_change_at: string | null;
  baseline_reset_pending: boolean;
}

export interface ChangeListItem {
  id: number;
  page_id: number;
  created_at: string;
  page_title?: string | null;
  page_url?: string | null;
  summary: string | null;
  notified_at: string | null;
  diff_length: number;
}

export interface ChangePage {
  items: ChangeListItem[];
  next_cursor: string | null;
}

export interface Change {
  id: number;
  page_id: number;
  created_at: string;
  diff: string;
  summary: string | null;
  notified_at: string | null;
}

export interface TelegramLink {
  code: string;
  deep_link: string;
  expires_at: string;
}

export interface AskResponse {
  answer: string;
}

export interface Features {
  telegram_enabled: boolean;
  ai_enabled: boolean;
  password_reset_enabled: boolean;
  semantic_search_enabled: boolean;
}


export interface Passkey {
  id: number;
  name: string;
  created_at: string;
  last_used_at: string | null;
  transports: string[];
}

export interface PasskeyRegistrationOptions {
  challenge: string;
  rp: { id: string; name: string };
  user: { id: string; name: string; displayName: string };
  pubKeyCredParams: { type: "public-key"; alg: number }[];
  timeout: number;
  attestation: AttestationConveyancePreference;
  authenticatorSelection: AuthenticatorSelectionCriteria;
  excludeCredentials: PublicKeyCredentialDescriptor[];
}

export interface PasskeyLoginOptions {
  challenge: string;
  rpId: string;
  timeout: number;
  userVerification: UserVerificationRequirement;
  allowCredentials: PublicKeyCredentialDescriptor[];
}

export interface WebAuthnCredentialJson {
  id: string;
  rawId: string;
  type: "public-key";
  response: Record<string, string | string[] | undefined>;
}
