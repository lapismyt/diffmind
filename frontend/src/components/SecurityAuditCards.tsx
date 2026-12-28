import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, errorMessage } from "../api";
import { formatDate, formatRelative } from "../format";
import type { AuditEvent, TrustedDevice } from "../types";
import { useToast } from "./Toast";

export function TrustedDevicesCard() {
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const devices = useQuery<TrustedDevice[]>({
    queryKey: ["trusted-devices"],
    queryFn: () => api<TrustedDevice[]>("/auth/2fa/trusted-devices"),
  });

  const revokeAll = useMutation({
    mutationFn: () =>
      api<void>("/auth/2fa/trusted-devices", { method: "DELETE" }),
    onSuccess: () => {
      queryClient.setQueryData(["trusted-devices"], []);
      notify("Trusted devices revoked.", "success");
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  return (
    <section className="card" id="trusted-devices">
      <div className="row-between">
        <h2>Trusted devices</h2>
        <button
          className="btn"
          type="button"
          onClick={() => revokeAll.mutate()}
          disabled={revokeAll.isPending || (devices.data?.length ?? 0) === 0}
        >
          Revoke all
        </button>
      </div>
      <p className="muted small">
        Devices that can sign in without a two-factor code while the trusted
        cookie is valid. Password changes and disabling 2FA revoke them.
      </p>
      {devices.isLoading ? <p className="muted">Loading...</p> : null}
      {devices.error ? (
        <div className="alert error" role="alert">
          {errorMessage(devices.error)}
        </div>
      ) : null}
      {devices.isSuccess && devices.data.length === 0 ? (
        <p className="muted small">No trusted devices.</p>
      ) : null}
      <div className="history-list">
        {devices.data?.map((device) => (
          <div key={device.id} className="history-item session-item">
            <div className="small break-all">
              {device.user_agent || "Unknown device"}
            </div>
            <div className="small muted">
              IP: {device.ip_address || "unknown"} · Last used:{" "}
              {formatDate(device.last_used_at)} · Expires:{" "}
              {formatDate(device.expires_at)}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

export function AuditLogCard() {
  const events = useQuery<AuditEvent[]>({
    queryKey: ["audit-events"],
    queryFn: () => api<AuditEvent[]>("/users/me/audit?limit=30"),
  });

  return (
    <section className="card" id="audit-log">
      <h2>Security activity</h2>
      <p className="muted small">
        Recent security events on your account. Passwords and tokens are never
        recorded here.
      </p>
      {events.isLoading ? <p className="muted">Loading...</p> : null}
      {events.error ? (
        <div className="alert error" role="alert">
          {errorMessage(events.error)}
        </div>
      ) : null}
      {events.isSuccess && events.data.length === 0 ? (
        <p className="muted small">No security events recorded yet.</p>
      ) : null}
      <div className="history-list">
        {events.data?.map((event) => (
          <div key={event.id} className="history-item session-item">
            <div className="row-between">
              <strong>{event.event.replaceAll("_", " ")}</strong>
              <time
                className="muted small"
                dateTime={event.created_at}
                title={formatDate(event.created_at)}
              >
                {formatRelative(event.created_at)}
              </time>
            </div>
            <div className="small muted">
              IP: {event.ip_address || "unknown"}
              {event.user_agent ? ` · ${event.user_agent}` : ""}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
