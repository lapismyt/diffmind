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
  ignore_patterns: string[];
  tags: TagRef[];
  folder: FolderRef | null;
  interval_seconds: number;
  is_active: boolean;
  notify_enabled: boolean;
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
