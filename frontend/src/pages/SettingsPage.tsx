import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, errorMessage, setToken } from "../api";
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
  const [notice, setNotice] = useState<string | null>(null);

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
      setNotice("Time zone saved.");
    },
    onError: (err) => setNotice(errorMessage(err)),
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
      setNotice("Notification settings saved.");
    },
    onError: (err) => setNotice(errorMessage(err)),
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
    onError: (err) => setNotice(errorMessage(err)),
  });

  const revokeOthers = useMutation({
    mutationFn: () => api<void>("/auth/sessions", { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["sessions"] });
      setNotice("Other sessions have been signed out.");
    },
    onError: (err) => setNotice(errorMessage(err)),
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
    if (
      !window.confirm(
        "Delete your account and all tracked pages, snapshots and change history? This cannot be undone.",
      )
    ) {
      return;
    }
    deleteAccount.mutate();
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
      {notice ? <div className="alert info">{notice}</div> : null}

      <div className="settings-top-grid">
      <section className="card">
        <h2>Time zone</h2>
        <p className="muted small">
          Used to format dates in Telegram notifications and emails.
        </p>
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
      </section>

      <section className="card">
        <h2>Notifications</h2>
        <p className="muted small">
          Choose when Telegram alerts are delivered. Times use your saved time zone
          ({notifications.data?.timezone || me.data?.timezone || "UTC"}).
        </p>
        {notifications.isLoading ? <p className="muted">Loading...</p> : null}
        {notifications.error ? (
          <div className="alert error">{errorMessage(notifications.error)}</div>
        ) : null}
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
      </section>
      </div>

      <section className="card">
        <h2>Change password</h2>
        <p className="muted small">
          Changing your password signs out every session, including this one.
        </p>
        <form className="form" onSubmit={handlePasswordChange}>
          <label>
            Current password
            <input
              type="password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              required
              autoComplete="current-password"
            />
          </label>
          <label>
            New password
            <input
              type="password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              required
              minLength={8}
              autoComplete="new-password"
              placeholder="At least 8 characters"
            />
          </label>
          <label>
            Confirm new password
            <input
              type="password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              required
              minLength={8}
              autoComplete="new-password"
            />
          </label>
          {passwordError ? <div className="alert error">{passwordError}</div> : null}
          <div className="row-actions">
            <button className="btn btn-primary" type="submit" disabled={changePassword.isPending}>
              {changePassword.isPending ? "Changing..." : "Change password"}
            </button>
          </div>
        </form>
      </section>

      <section className="card">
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
          <div className="alert error">{errorMessage(sessions.error)}</div>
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

      <section className="card card-danger">
        <h2>Delete account</h2>
        <p className="muted small">
          Permanently removes your account, tracked pages, snapshots, change history and
          linked Telegram integration. This cannot be undone.
        </p>
        <form className="form" onSubmit={handleDelete}>
          <label>
            Confirm with your password
            <input
              type="password"
              value={deletePassword}
              onChange={(e) => setDeletePassword(e.target.value)}
              required
              autoComplete="current-password"
            />
          </label>
          {deleteError ? <div className="alert error">{deleteError}</div> : null}
          <div className="row-actions">
            <button className="btn btn-danger" type="submit" disabled={deleteAccount.isPending}>
              {deleteAccount.isPending ? "Deleting..." : "Delete account"}
            </button>
          </div>
        </form>
      </section>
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
