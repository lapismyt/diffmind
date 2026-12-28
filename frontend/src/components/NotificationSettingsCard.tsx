import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import type { NotificationMode, NotificationSettings } from "../types";
import { useToast } from "./Toast";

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

export default function NotificationSettingsCard({
  fallbackTimezone,
}: {
  fallbackTimezone: string;
}) {
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [notificationMode, setNotificationMode] =
    useState<NotificationMode>("instant");
  const [digestHour, setDigestHour] = useState(9);
  const [digestWeekday, setDigestWeekday] = useState(0);
  const [quietHoursEnabled, setQuietHoursEnabled] = useState(false);
  const [quietHoursStart, setQuietHoursStart] = useState("22:00");
  const [quietHoursEnd, setQuietHoursEnd] = useState("08:00");
  const [emailEnabled, setEmailEnabled] = useState(false);
  const [webhookUrl, setWebhookUrl] = useState("");
  const [initialized, setInitialized] = useState(false);

  const notifications = useQuery<NotificationSettings>({
    queryKey: ["notification-settings"],
    queryFn: () => api<NotificationSettings>("/users/me/notifications"),
  });

  useEffect(() => {
    if (notifications.data && !initialized) {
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
      setEmailEnabled(Boolean(notifications.data.email_notifications_enabled));
      setWebhookUrl(notifications.data.webhook_url ?? "");
      setInitialized(true);
    }
  }, [notifications.data, initialized]);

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
          email_notifications_enabled: emailEnabled,
          webhook_url: webhookUrl.trim() || null,
        }),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["notification-settings"], data);
      setEmailEnabled(data.email_notifications_enabled);
      setWebhookUrl(data.webhook_url ?? "");
      notify("Notification settings saved.", "success");
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  async function copyWebhookSecret(secret: string) {
    try {
      await navigator.clipboard.writeText(secret);
      notify("Webhook signing secret copied.", "success");
    } catch {
      notify("Could not copy the secret; select and copy it manually.", "error");
    }
  }

  return (
    <section className="card" id="notifications">
      <h2>Notifications</h2>
      <p className="muted small">
        Choose when alerts are delivered. Times use your saved time zone (
        {notifications.data?.timezone || fallbackTimezone || "UTC"}).
      </p>
      {!initialized && !notifications.error ? (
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
      {initialized ? (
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

          <h3>Additional channels</h3>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={emailEnabled}
              onChange={(e) => setEmailEnabled(e.target.checked)}
            />
            Email change notifications (requires a verified email address)
          </label>
          <label>
            Webhook URL (optional)
            <input
              type="url"
              value={webhookUrl}
              onChange={(e) => setWebhookUrl(e.target.value)}
              placeholder="https://example.com/hooks/diffmind"
              maxLength={2048}
            />
          </label>
          <p className="muted small">
            Webhooks receive a JSON POST with a sha256 HMAC signature in the
            X-DiffMind-Signature header, signed with the secret shown once when
            a webhook URL is first saved.
          </p>
          {notifications.data?.webhook_secret ? (
            <div className="alert info">
              <div className="small muted">Signing secret</div>
              <code className="break-all">{notifications.data.webhook_secret}</code>
              <div className="row-actions">
                <button
                  className="btn btn-ghost btn-sm"
                  type="button"
                  onClick={() =>
                    copyWebhookSecret(notifications.data?.webhook_secret ?? "")
                  }
                >
                  Copy secret
                </button>
              </div>
            </div>
          ) : null}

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
  );
}
