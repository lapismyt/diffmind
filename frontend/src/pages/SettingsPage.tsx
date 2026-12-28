import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, errorMessage, setToken } from "../api";
import { ConfirmDialog } from "../components/Dialog";
import NotificationSettingsCard from "../components/NotificationSettingsCard";
import PasskeySettingsCard from "../components/PasskeySettingsCard";
import TwoFactorCard from "../components/TwoFactorCard";
import PasswordInput from "../components/PasswordInput";
import {
  AuditLogCard,
  TrustedDevicesCard,
} from "../components/SecurityAuditCards";
import { useToast } from "../components/Toast";
import type { Session, User } from "../types";
import { formatDate } from "../format";

const FALLBACK_TIMEZONES = [
  "UTC",
  "Europe/London",
  "Europe/Berlin",
  "Europe/Moscow",
  "Asia/Almaty",
  "Asia/Tokyo",
  "America/New_York",
  "America/Los_Angeles",
];

function listTimezones(): string[] {
  try {
    const supported = (
      Intl as unknown as { supportedValuesOf?: (key: string) => string[] }
    ).supportedValuesOf?.("timeZone");
    if (supported && supported.length > 0) return supported;
  } catch {
    // Fall back to a short list in older browsers.
  }
  return FALLBACK_TIMEZONES;
}

function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export default function SettingsPage() {
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const timezones = listTimezones();
  const [timezone, setTimezone] = useState(browserTimezone());
  const [timezoneInitialized, setTimezoneInitialized] = useState(false);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [deletePassword, setDeletePassword] = useState("");
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);

  const me = useQuery<User>({
    queryKey: ["me"],
    queryFn: () => api<User>("/users/me"),
  });

  const sessions = useQuery<Session[]>({
    queryKey: ["sessions"],
    queryFn: () => api<Session[]>("/auth/sessions"),
  });

  useEffect(() => {
    if (me.data && !timezoneInitialized) {
      setTimezone(me.data.timezone || browserTimezone());
      setTimezoneInitialized(true);
    }
  }, [me.data, timezoneInitialized]);

  function logoutLocally() {
    setToken(null);
    window.dispatchEvent(new Event("diffmind:unauthorized"));
  }

  const saveTimezone = useMutation({
    mutationFn: () =>
      api<User>("/users/me", {
        method: "PATCH",
        body: JSON.stringify({ timezone }),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["me"], data);
      queryClient.invalidateQueries({ queryKey: ["notification-settings"] });
      notify("Time zone saved.", "success");
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const changePassword = useMutation({
    mutationFn: () =>
      api<void>("/auth/password/change", {
        method: "POST",
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
        }),
      }),
    onSuccess: () => logoutLocally(),
    onError: (err) => setPasswordError(errorMessage(err)),
  });

  const revokeSession = useMutation({
    mutationFn: (session: Session) =>
      api<void>(`/auth/sessions/${session.id}`, { method: "DELETE" }),
    onSuccess: (_data, session) => {
      if (session.is_current) {
        logoutLocally();
        return;
      }
      queryClient.invalidateQueries({ queryKey: ["sessions"] });
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const revokeOthers = useMutation({
    mutationFn: () => api<void>("/auth/sessions", { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["sessions"] });
      notify("Other sessions have been signed out.", "success");
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const deleteAccount = useMutation({
    mutationFn: () =>
      api<void>("/users/me", {
        method: "DELETE",
        body: JSON.stringify({ password: deletePassword }),
      }),
    onSuccess: () => logoutLocally(),
    onError: (err) => setDeleteError(errorMessage(err)),
  });

  function handlePasswordChange(event: FormEvent) {
    event.preventDefault();
    setPasswordError(null);
    if (newPassword !== confirmPassword) {
      setPasswordError("New passwords do not match");
      return;
    }
    changePassword.mutate();
  }

  function handleDelete(event: FormEvent) {
    event.preventDefault();
    setDeleteError(null);
    setConfirmDeleteOpen(true);
  }

  return (
    <div className="stack settings-page">
      <div className="page-intro-row">
        <div>
          <Link to="/" className="back-link">
            &larr; All trackers
          </Link>
          <h1>Account settings</h1>
          <p className="muted section-subtitle">
            Manage your profile, notifications, security and sessions.
          </p>
        </div>
      </div>
      <div className="settings-layout">
        <nav className="settings-nav" aria-label="Settings sections">
          <a href="#time-zone">Time zone</a>
          <a href="#notifications">Notifications</a>
          <a href="#password">Password</a>
          <a href="#two-factor">Two-factor</a>
          <a href="#passkeys">Passkeys</a>
          <a href="#trusted-devices">Trusted devices</a>
          <a href="#sessions">Sessions</a>
          <a href="#audit-log">Security activity</a>
          <a href="#danger-zone" className="settings-nav-danger">
            Danger zone
          </a>
        </nav>
        <div className="settings-content stack">
      <div className="settings-top-grid">
      <section className="card" id="time-zone">
        <h2>Time zone</h2>
        <p className="muted small">
          Used to format dates in Telegram notifications and emails.
        </p>
        {timezoneInitialized ? (
          <form
            className="form"
            onSubmit={(event) => {
              event.preventDefault();
              saveTimezone.mutate();
            }}
          >
            <label>
              Time zone
              <select value={timezone} onChange={(e) => setTimezone(e.target.value)}>
                {currentTimezoneOption(timezones, timezone, me.data?.timezone)}
              </select>
            </label>
            <div className="row-actions">
              <button
                className="btn btn-primary"
                type="submit"
                disabled={saveTimezone.isPending || timezone === me.data?.timezone}
              >
                {saveTimezone.isPending ? "Saving..." : "Save time zone"}
              </button>
            </div>
          </form>
        ) : (
          <p className="muted">Loading...</p>
        )}
      </section>

        <NotificationSettingsCard
          fallbackTimezone={me.data?.timezone || "UTC"}
        />
      </div>

      <section className="card" id="password">
        <h2>Change password</h2>
        <p className="muted small">
          Changing your password signs out every session, including this one.
        </p>
        <form className="form" onSubmit={handlePasswordChange}>
          <PasswordInput
            label="Current password"
            value={currentPassword}
            onChange={(e) => setCurrentPassword(e.target.value)}
            required
            autoComplete="current-password"
          />
          <PasswordInput
            label="New password"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            required
            minLength={8}
            autoComplete="new-password"
            placeholder="At least 8 characters"
          />
          <PasswordInput
            label="Confirm new password"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            required
            minLength={8}
            autoComplete="new-password"
          />
          {passwordError ? (
            <div className="alert error" role="alert">
              {passwordError}
            </div>
          ) : null}
          <div className="row-actions">
            <button className="btn btn-primary" type="submit" disabled={changePassword.isPending}>
              {changePassword.isPending ? "Changing..." : "Change password"}
            </button>
          </div>
        </form>
      </section>

      <TwoFactorCard enabled={Boolean(me.data?.totp_enabled)} />

      <PasskeySettingsCard />

      <section className="card" id="sessions">
        <div className="row-between">
          <h2>Active sessions</h2>
          <button
            className="btn"
            onClick={() => revokeOthers.mutate()}
            disabled={revokeOthers.isPending || (sessions.data?.length ?? 0) < 2}
          >
            Sign out other devices
          </button>
        </div>
        {sessions.isLoading ? (
          <div className="loading-card">
            <span className="spinner" aria-hidden="true" />
            <span className="muted">Loading...</span>
          </div>
        ) : null}
        {sessions.error ? (
          <div className="alert error" role="alert">
            {errorMessage(sessions.error)}
          </div>
        ) : null}
        <div className="history-list">
          {sessions.data?.map((session) => (
            <div key={session.id} className="history-item session-item">
              <div className="row-between">
                <strong>{session.is_current ? "This device" : "Session"}</strong>
                <button
                  className="btn btn-danger"
                  onClick={() => revokeSession.mutate(session)}
                  disabled={revokeSession.isPending}
                >
                  Sign out
                </button>
              </div>
              <div className="small muted break-all">{session.user_agent || "Unknown device"}</div>
              <div className="small muted">
                IP: {session.ip_address || "unknown"} · Last used:{" "}
                {formatDate(session.last_used_at)} · Expires: {formatDate(session.expires_at)}
              </div>
            </div>
          ))}
        </div>
      </section>

      <TrustedDevicesCard />

      <AuditLogCard />

      <section className="card card-danger" id="danger-zone">
        <h2>Delete account</h2>
        <p className="muted small">
          Permanently removes your account, tracked pages, snapshots, change history and
          linked Telegram integration. This cannot be undone.
        </p>
        <form className="form" onSubmit={handleDelete}>
          <PasswordInput
            label="Confirm with your password"
            value={deletePassword}
            onChange={(e) => setDeletePassword(e.target.value)}
            required
            autoComplete="current-password"
          />
          {deleteError ? (
            <div className="alert error" role="alert">
              {deleteError}
            </div>
          ) : null}
          <div className="row-actions">
            <button className="btn btn-danger" type="submit" disabled={deleteAccount.isPending}>
              {deleteAccount.isPending ? "Deleting..." : "Delete account"}
            </button>
          </div>
        </form>
      </section>
      <ConfirmDialog
        open={confirmDeleteOpen}
        title="Delete account"
        message="Delete your account and all tracked pages, snapshots and change history? This cannot be undone."
        confirmLabel="Delete account"
        danger
        pending={deleteAccount.isPending}
        onConfirm={() => {
          setConfirmDeleteOpen(false);
          deleteAccount.mutate();
        }}
        onCancel={() => setConfirmDeleteOpen(false)}
      />
        </div>
      </div>
    </div>
  );
}

function currentTimezoneOption(
  timezones: string[],
  selected: string,
  saved: string | null | undefined,
) {
  const values = new Set(timezones);
  values.add(selected);
  if (saved) values.add(saved);
  return Array.from(values)
    .sort((a, b) => a.localeCompare(b))
    .map((zone) => (
      <option key={zone} value={zone}>
        {zone}
      </option>
    ));
}
