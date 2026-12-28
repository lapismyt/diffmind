import { useMutation, useQueryClient } from "@tanstack/react-query";
import QRCode from "qrcode";
import { FormEvent, useState } from "react";
import { api, errorMessage } from "../api";
import { CheckIcon, CopyIcon } from "./Icons";
import PasswordInput from "./PasswordInput";
import { useToast } from "./Toast";

export default function TwoFactorCard({ enabled }: { enabled: boolean }) {
  const queryClient = useQueryClient();
  const { notify } = useToast();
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


  return (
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

      {!enabled && !totpSetup ? (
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

      {!enabled && totpSetup ? (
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

      {enabled ? (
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
  );
}
