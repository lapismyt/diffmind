import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, errorMessage } from "../api";
import { formatDate } from "../format";
import type { Passkey, PasskeyRegistrationOptions } from "../types";
import { createPasskey, passkeysSupported } from "../webauthn";
import { useToast } from "./Toast";

export default function PasskeySettingsCard() {
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");

  const passkeys = useQuery<Passkey[]>({
    queryKey: ["passkeys"],
    queryFn: () => api<Passkey[]>("/auth/passkeys"),
  });

  const register = useMutation({
    mutationFn: async () => {
      const options = await api<PasskeyRegistrationOptions>(
        "/auth/passkeys/register/options",
        { method: "POST" },
      );
      const credential = await createPasskey(options);
      return api<Passkey>("/auth/passkeys/register/verify", {
        method: "POST",
        body: JSON.stringify({
          name: name.trim() || "Passkey",
          password,
          credential,
        }),
      });
    },
    onSuccess: () => {
      setName("");
      setPassword("");
      queryClient.invalidateQueries({ queryKey: ["passkeys"] });
      notify("Passkey registered.", "success");
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const remove = useMutation({
    mutationFn: (id: number) =>
      api<void>(`/auth/passkeys/${id}`, {
        method: "DELETE",
        body: JSON.stringify({ password }),
      }),
    onSuccess: () => {
      setPassword("");
      queryClient.invalidateQueries({ queryKey: ["passkeys"] });
      notify("Passkey removed.", "success");
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const supported = passkeysSupported();

  return (
    <section className="card" id="passkeys">
      <h2>Passkeys</h2>
      <p className="muted small">
        Sign in with your device biometrics or security key instead of a
        password. Passkeys are bound to this site&apos;s domain.
      </p>
      {!supported ? (
        <p className="muted small">
          This browser does not support passkeys (WebAuthn).
        </p>
      ) : (
        <form
          className="form row-form"
          onSubmit={(event) => {
            event.preventDefault();
            register.mutate();
          }}
        >
          <label className="grow">
            Passkey name
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={64}
              placeholder="Laptop"
            />
          </label>
          <label className="grow">
            Current password
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
              required
            />
          </label>
          <div className="row-actions">
            <button
              className="btn btn-primary"
              type="submit"
              disabled={register.isPending || !password}
            >
              {register.isPending ? "Waiting for device..." : "Add passkey"}
            </button>
          </div>
        </form>
      )}
      {passkeys.error ? (
        <div className="alert error" role="alert">
          {errorMessage(passkeys.error)}
        </div>
      ) : null}
      {passkeys.isSuccess && passkeys.data.length === 0 ? (
        <p className="muted small">No passkeys registered yet.</p>
      ) : null}
      <div className="history-list">
        {passkeys.data?.map((passkey) => (
          <div key={passkey.id} className="history-item session-item">
            <div className="row-between">
              <strong>{passkey.name}</strong>
              <button
                className="btn btn-danger btn-sm"
                type="button"
                onClick={() => remove.mutate(passkey.id)}
                disabled={remove.isPending || !password}
                title={
                  !password
                    ? "Enter your current password above to remove a passkey"
                    : undefined
                }
              >
                Remove
              </button>
            </div>
            <div className="small muted">
              Added: {formatDate(passkey.created_at)} · Last used:{" "}
              {formatDate(passkey.last_used_at)}
              {passkey.transports.length
                ? ` · ${passkey.transports.join(", ")}`
                : ""}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
