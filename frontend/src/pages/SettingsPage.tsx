import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import QRCode from "qrcode";
import { FormEvent, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, errorMessage, setToken } from "../api";
import { ConfirmDialog } from "../components/Dialog";
import { CheckIcon, CopyIcon } from "../components/Icons";
import PasswordInput from "../components/PasswordInput";
import { useToast } from "../components/Toast";
import type { NotificationMode, NotificationSettings, Session, User } from "../types";
import { formatDate } from "./DashboardPage";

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

const WEEKDAYS = [
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
  "Sunday",
];

function hourLabel(hour: number): string {
  return `${String(hour).padStart(2, "0")}:00`;
}

export default function SettingsPage() {
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const timezones = listTimezones();
  const [timezone, setTimezone] = useState(browserTimezone());
  const [timezoneInitialized, setTimezoneInitialized] = useState(false);
  const [notificationMode, setNotificationMode] =
    useState<NotificationMode>("instant");
  const [digestHour, setDigestHour] = useState(9);
  const [digestWeekday, setDigestWeekday] = useState(0);
  const [quietHoursEnabled, setQuietHoursEnabled] = useState(false);
  const [quietHoursStart, setQuietHoursStart] = useState("22:00");
  const [quietHoursEnd, setQuietHoursEnd] = useState("08:00");
  const [notificationsInitialized, setNotificationsInitialized] = useState(false);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [deletePassword, setDeletePassword] = useState("");
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [twoFactorError, setTwoFactorError] = useState<string | null>(null);
  const [totpSetup, setTotpSetup] = useState<{
    secret: string;
    otpauth_uri: string;
  } | null>(null);
  const [totpQr, setTotpQr] = useState<string | null>(null);
  const [totpCode, setTotpCode] = useState("");
  const [recoveryCodes, setRecoveryCodes] = useState<string[] | null>(null);
  const [regeneratePassword, setRegeneratePassword] = useState("");
  const [regenerateCode, setRegenerateCode] = useState("");
  const [disablePassword, setDisablePassword] = useState("");
  const [disableCode, setDisableCode] = useState("");
  const [copiedCodes, setCopiedCodes] = useState(false);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);

  const me = useQuery<User>({
    queryKey: ["me"],
    queryFn: () => api<User>("/users/me"),
  });

  const notifications = useQuery<NotificationSettings>({
    queryKey: ["notification-settings"],
    queryFn: () => api<NotificationSettings>("/users/me/notifications"),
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

  useEffect(() => {
    if (notifications.data && !notificationsInitialized) {
      setNotificationMode(notifications.data.mode);
      setDigestHour(notifications.data.digest_hour);
      setDigestWeekday(notifications.data.digest_weekday);
      setQuietHoursEnabled(
        notifications.data.quiet_hours_start !== null &&
          notifications.data.quiet_hours_end !== null,
      );
      if (notifications.data.quiet_hours_start) {
        setQuietHoursStart(notifications.data.quiet_hours_start);
      }
      if (notifications.data.quiet_hours_end) {
        setQuietHoursEnd(notifications.data.quiet_hours_end);
      }
      setNotificationsInitialized(true);
    }
  }, [notifications.data, notificationsInitialized]);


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

  const saveNotifications = useMutation({
    mutationFn: () =>
      api<NotificationSettings>("/users/me/notifications", {
        method: "PATCH",
        body: JSON.stringify({
          mode: notificationMode,
          digest_hour: digestHour,
          digest_weekday: digestWeekday,
          quiet_hours_start: quietHoursEnabled ? quietHoursStart : null,
          quiet_hours_end: quietHoursEnabled ? quietHoursEnd : null,
        }),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["notification-settings"], data);
      notify("Notification settings saved.", "success");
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

  const startTotpSetup = useMutation({
    mutationFn: () =>
      api<{ secret: string; otpauth_uri: string }>("/auth/2fa/setup", {
        method: "POST",
      }),
    onSuccess: async (data) => {
      setTotpSetup(data);
      setTotpCode("");
      setTwoFactorError(null);
      setRecoveryCodes(null);
      setCopiedCodes(false);
      try {
        const dataUrl = await QRCode.toDataURL(data.otpauth_uri, {
          width: 220,
          margin: 1,
          errorCorrectionLevel: "M",
        });
        setTotpQr(dataUrl);
      } catch {
        setTotpQr(null);
      }
    },
    onError: (err) => setTwoFactorError(errorMessage(err)),
  });

  const enableTotp = useMutation({
    mutationFn: () =>
      api<{ recovery_codes: string[] }>("/auth/2fa/enable", {
        method: "POST",
        body: JSON.stringify({ code: totpCode }),
      }),
    onSuccess: (data) => {
      setRecoveryCodes(data.recovery_codes);
      setTotpSetup(null);
      setTotpQr(null);
      setTotpCode("");
      setTwoFactorError(null);
      setCopiedCodes(false);
      queryClient.setQueryData<User>(["me"], (old) =>
        old ? { ...old, totp_enabled: true } : old,
      );
      queryClient.invalidateQueries({ queryKey: ["me"] });
      notify("Two-factor authentication enabled.", "success");
    },
    onError: (err) => setTwoFactorError(errorMessage(err)),
  });

  const regenerateRecoveryCodes = useMutation({
    mutationFn: () =>
      api<{ recovery_codes: string[] }>("/auth/2fa/recovery-codes/regenerate", {
        method: "POST",
        body: JSON.stringify({
          password: regeneratePassword,
          code: regenerateCode,
        }),
      }),
    onSuccess: (data) => {
      setRecoveryCodes(data.recovery_codes);
      setRegeneratePassword("");
      setRegenerateCode("");
      setTwoFactorError(null);
      setCopiedCodes(false);
      notify("Recovery codes regenerated. Old codes no longer work.", "success");
    },
    onError: (err) => setTwoFactorError(errorMessage(err)),
  });

  const disableTotp = useMutation({
    mutationFn: () =>
      api<void>("/auth/2fa/disable", {
        method: "POST",
        body: JSON.stringify({ password: disablePassword, code: disableCode }),
      }),
    onSuccess: () => {
      setDisablePassword("");
      setDisableCode("");
      setTotpSetup(null);
      setTotpQr(null);
      setRecoveryCodes(null);
      setCopiedCodes(false);
      setTwoFactorError(null);
      queryClient.setQueryData<User>(["me"], (old) =>
        old ? { ...old, totp_enabled: false } : old,
      );
      queryClient.invalidateQueries({ queryKey: ["me"] });
      queryClient.invalidateQueries({ queryKey: ["sessions"] });
      notify("Two-factor authentication disabled.", "success");
    },
    onError: (err) => setTwoFactorError(errorMessage(err)),
  });

  function handleEnableTotp(event: FormEvent) {
    event.preventDefault();
    setTwoFactorError(null);
    enableTotp.mutate();
  }

  function handleRegenerateCodes(event: FormEvent) {
    event.preventDefault();
    setTwoFactorError(null);
    regenerateRecoveryCodes.mutate();
  }

  function handleDisableTotp(event: FormEvent) {
    event.preventDefault();
    setTwoFactorError(null);
    disableTotp.mutate();
  }

  function cancelTotpSetup() {
    setTotpSetup(null);
    setTotpQr(null);
    setTotpCode("");
    setTwoFactorError(null);
  }

  async function copyRecoveryCodes() {
    if (!recoveryCodes) return;
    try {
      await navigator.clipboard.writeText(recoveryCodes.join("\n"));
      setCopiedCodes(true);
    } catch {
      setTwoFactorError("Could not copy codes. Select and copy them manually.");
    }
  }

  function downloadRecoveryCodes() {
    if (!recoveryCodes) return;
    const content = [
      "DiffMind recovery codes",
      "Each code can be used once to sign in when you lose access to your authenticator app.",
      "",
      ...recoveryCodes,
      "",
    ].join("\n");
    const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "diffmind-recovery-codes.txt";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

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
          <a href="#sessions">Sessions</a>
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

      <section className="card" id="notifications">
        <h2>Notifications</h2>
        <p className="muted small">
          Choose when Telegram alerts are delivered. Times use your saved time zone
          ({notifications.data?.timezone || me.data?.timezone || "UTC"}).
        </p>
        {!notificationsInitialized && !notifications.error ? (
          <p className="muted">Loading...</p>
        ) : null}
        {notifications.error ? (
          <div className="alert error" role="alert">
            {errorMessage(notifications.error)}{" "}
            <button
              className="btn btn-ghost btn-sm"
              type="button"
              onClick={() => notifications.refetch()}
            >
              Retry
            </button>
          </div>
        ) : null}
        {notificationsInitialized ? (
        <form
          className="form"
          onSubmit={(event) => {
            event.preventDefault();
            saveNotifications.mutate();
          }}
        >
          <label>
            Notification mode
            <select
              value={notificationMode}
              onChange={(e) => setNotificationMode(e.target.value as NotificationMode)}
            >
              <option value="instant">Instant</option>
              <option value="daily_digest">Daily digest</option>
              <option value="weekly_digest">Weekly digest</option>
            </select>
          </label>

          {notificationMode !== "instant" ? (
            <div className="row-form">
              <label>
                Digest time
                <select
                  value={digestHour}
                  onChange={(e) => setDigestHour(Number(e.target.value))}
                >
                  {Array.from({ length: 24 }, (_, hour) => (
                    <option key={hour} value={hour}>
                      {hourLabel(hour)}
                    </option>
                  ))}
                </select>
              </label>
              {notificationMode === "weekly_digest" ? (
                <label>
                  Day of week
                  <select
                    value={digestWeekday}
                    onChange={(e) => setDigestWeekday(Number(e.target.value))}
                  >
                    {WEEKDAYS.map((day, index) => (
                      <option key={day} value={index}>
                        {day}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}
            </div>
          ) : null}

          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={quietHoursEnabled}
              onChange={(e) => setQuietHoursEnabled(e.target.checked)}
            />
            Use quiet hours
          </label>

          {quietHoursEnabled ? (
            <div className="row-form">
              <label>
                Quiet hours start
                <input
                  type="time"
                  value={quietHoursStart}
                  onChange={(e) => setQuietHoursStart(e.target.value)}
                  required
                />
              </label>
              <label>
                Quiet hours end
                <input
                  type="time"
                  value={quietHoursEnd}
                  onChange={(e) => setQuietHoursEnd(e.target.value)}
                  required
                />
              </label>
            </div>
          ) : null}
          <p className="muted small">
            Notifications that fall inside quiet hours are delivered when the window
            ends. Windows may cross midnight (for example 22:00 to 08:00).
          </p>

          <div className="row-actions">
            <button
              className="btn btn-primary"
              type="submit"
              disabled={saveNotifications.isPending || notifications.isLoading}
            >
              {saveNotifications.isPending ? "Saving..." : "Save notification settings"}
            </button>
          </div>
        </form>
        ) : null}
      </section>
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

      <section className="card" id="two-factor">
        <h2>Two-factor authentication</h2>
        <p className="muted small">
          Require a one-time code from an authenticator app in addition to your
          password when signing in.
        </p>
        {twoFactorError ? (
          <div className="alert error" role="alert">
            {twoFactorError}
          </div>
        ) : null}

        {recoveryCodes ? (
          <div className="recovery-panel">
            <p>
              <strong>Save your recovery codes.</strong> They will be shown only
              once. Each code can be used once to sign in if you lose your
              authenticator device.
            </p>
            <div className="recovery-code-grid" aria-label="Recovery codes">
              {recoveryCodes.map((code) => (
                <code key={code}>{code}</code>
              ))}
            </div>
            <div className="row-actions">
              <button className="btn" type="button" onClick={copyRecoveryCodes}>
                {copiedCodes ? <CheckIcon /> : <CopyIcon />}
                {copiedCodes ? "Copied" : "Copy codes"}
              </button>
              <button className="btn" type="button" onClick={downloadRecoveryCodes}>
                Download codes
              </button>
              <button
                className="btn btn-primary"
                type="button"
                onClick={() => {
                  setRecoveryCodes(null);
                  setCopiedCodes(false);
                }}
              >
                I have saved these codes
              </button>
            </div>
          </div>
        ) : null}

        {!me.data?.totp_enabled && !totpSetup ? (
          <div className="two-factor-status">
            <p>
              Status: <strong>Off</strong>
            </p>
            <button
              className="btn btn-primary"
              type="button"
              onClick={() => startTotpSetup.mutate()}
              disabled={startTotpSetup.isPending}
            >
              {startTotpSetup.isPending
                ? "Preparing..."
                : "Set up two-factor authentication"}
            </button>
          </div>
        ) : null}

        {!me.data?.totp_enabled && totpSetup ? (
          <div className="totp-setup">
            <p>
              Scan this QR code with your authenticator app, or enter the key
              manually. Then confirm with the 6-digit code the app shows.
            </p>
            {totpQr ? (
              <img
                className="totp-qr"
                src={totpQr}
                alt="QR code for authenticator app"
              />
            ) : null}
            <p className="muted small">Manual setup key:</p>
            <code className="totp-secret">{totpSetup.secret}</code>
            <div>
              <a className="btn btn-ghost btn-sm" href={totpSetup.otpauth_uri}>
                Open in authenticator app
              </a>
            </div>
            <form className="form" onSubmit={handleEnableTotp}>
              <label>
                Authentication code
                <input
                  value={totpCode}
                  onChange={(e) => setTotpCode(e.target.value)}
                  required
                  autoComplete="one-time-code"
                  placeholder="123456"
                />
              </label>
              <div className="row-actions">
                <button
                  className="btn btn-primary"
                  type="submit"
                  disabled={enableTotp.isPending}
                >
                  {enableTotp.isPending
                    ? "Enabling..."
                    : "Enable two-factor authentication"}
                </button>
                <button
                  className="btn btn-ghost"
                  type="button"
                  onClick={cancelTotpSetup}
                  disabled={enableTotp.isPending}
                >
                  Cancel
                </button>
              </div>
            </form>
          </div>
        ) : null}

        {me.data?.totp_enabled ? (
          <div className="two-factor-enabled">
            <p>
              Status: <strong>On</strong>. Signing in requires a code from your
              authenticator app or a recovery code.
            </p>
            <form className="form" onSubmit={handleRegenerateCodes}>
              <h3>Regenerate recovery codes</h3>
              <p className="muted small">
                Replaces all existing recovery codes. Old codes stop working
                immediately.
              </p>
              <div className="row-form">
                <PasswordInput
                  label="Current password"
                  value={regeneratePassword}
                  onChange={(e) => setRegeneratePassword(e.target.value)}
                  required
                  autoComplete="current-password"
                />
                <label>
                  Authentication code
                  <input
                    value={regenerateCode}
                    onChange={(e) => setRegenerateCode(e.target.value)}
                    required
                    autoComplete="one-time-code"
                    placeholder="123456 or recovery code"
                  />
                </label>
              </div>
              <div className="row-actions">
                <button
                  className="btn"
                  type="submit"
                  disabled={regenerateRecoveryCodes.isPending}
                >
                  {regenerateRecoveryCodes.isPending
                    ? "Generating..."
                    : "Regenerate recovery codes"}
                </button>
              </div>
            </form>
            <form className="form" onSubmit={handleDisableTotp}>
              <h3>Disable two-factor authentication</h3>
              <div className="row-form">
                <PasswordInput
                  label="Password"
                  value={disablePassword}
                  onChange={(e) => setDisablePassword(e.target.value)}
                  required
                  autoComplete="current-password"
                />
                <label>
                  Recovery or authenticator code
                  <input
                    value={disableCode}
                    onChange={(e) => setDisableCode(e.target.value)}
                    required
                    autoComplete="one-time-code"
                    placeholder="123456 or XXXX-XXXX"
                  />
                </label>
              </div>
              <div className="row-actions">
                <button
                  className="btn btn-danger"
                  type="submit"
                  disabled={disableTotp.isPending}
                >
                  {disableTotp.isPending
                    ? "Disabling..."
                    : "Disable two-factor authentication"}
                </button>
              </div>
            </form>
          </div>
        ) : null}
      </section>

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
