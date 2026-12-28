import { FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api, errorMessage } from "../api";
import BrandMark from "../components/BrandMark";
import { SpinnerIcon } from "../components/Icons";
import PasswordInput from "../components/PasswordInput";
import type {
  PasskeyLoginOptions,
  TwoFactorChallenge,
  User,
} from "../types";
import { getPasskeyAssertion, passkeysSupported } from "../webauthn";
import { useFeatures } from "../useFeatures";

interface Props {
  onAuthed: (token: string) => void;
}

export default function AuthPage({ onAuthed }: Props) {
  const features = useFeatures();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [pendingEmail, setPendingEmail] = useState<string | null>(null);
  const [needsVerification, setNeedsVerification] = useState(false);
  const [challengeToken, setChallengeToken] = useState<string | null>(null);
  const [code, setCode] = useState("");

  async function login() {
    const result = await api<{ access_token: string } | TwoFactorChallenge>(
      "/auth/login",
      {
        method: "POST",
        body: JSON.stringify({ email, password }),
      },
    );
    if ("two_factor_required" in result) {
      setChallengeToken(result.challenge_token);
      setCode("");
      setError(null);
      setInfo(null);
      return;
    }
    onAuthed(result.access_token);
  }

  async function loginWithPasskey() {
    setError(null);
    setInfo(null);
    setLoading(true);
    try {
      const options = await api<PasskeyLoginOptions>(
        "/auth/passkeys/login/options",
        {
          method: "POST",
          body: JSON.stringify({ email }),
        },
      );
      const credential = await getPasskeyAssertion(options);
      const result = await api<{ access_token: string }>(
        "/auth/passkeys/login/verify",
        {
          method: "POST",
          body: JSON.stringify({ credential }),
        },
      );
      onAuthed(result.access_token);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }

  async function verifyCode(event: FormEvent) {
    event.preventDefault();
    if (!challengeToken) return;
    setError(null);
    setInfo(null);
    setLoading(true);
    try {
      const result = await api<{ access_token: string }>("/auth/login/2fa", {
        method: "POST",
        body: JSON.stringify({ challenge_token: challengeToken, code }),
      });
      onAuthed(result.access_token);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }

  function backToPassword() {
    setChallengeToken(null);
    setCode("");
    setError(null);
    setInfo(null);
  }

  function switchMode(next: "login" | "register") {
    setMode(next);
    setError(null);
    setInfo(null);
    setNeedsVerification(false);
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setInfo(null);
    setLoading(true);
    try {
      if (mode === "register") {
        const user = await api<User>("/auth/register", {
          method: "POST",
          body: JSON.stringify({ email, password }),
        });
        if (!user.email_verified) {
          setPendingEmail(email);
          return;
        }
      }
      await login();
    } catch (err) {
      setError(errorMessage(err));
      setNeedsVerification(err instanceof ApiError && err.status === 403);
    } finally {
      setLoading(false);
    }
  }

  async function resend() {
    setError(null);
    setInfo(null);
    setLoading(true);
    try {
      await api<{ accepted: boolean }>("/auth/verify-email/resend", {
        method: "POST",
        body: JSON.stringify({ email: pendingEmail ?? email }),
      });
      setInfo(
        "If an unverified account exists for this address, a new email is on its way. Check your inbox and spam folder.",
      );
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }

  if (pendingEmail) {
    return (
      <div className="auth-wrap">
        <div className="auth-card">
          <div className="auth-brand-row">
            <BrandMark size="lg" />
            <div>
              <h1 className="brand auth-brand">DiffMind</h1>
              <p className="auth-tagline">Track pages. Catch changes.</p>
            </div>
          </div>
          <h2 className="auth-title">Check your email</h2>
          <p className="muted">
            We sent a verification link to <strong>{pendingEmail}</strong>. Open it
            to finish creating your account.
          </p>
          {info ? (
            <div className="alert success" role="status">
              {info}
            </div>
          ) : null}
          {error ? (
            <div className="alert error" role="alert">
              {error}
            </div>
          ) : null}
          <button className="btn btn-primary" onClick={resend} disabled={loading}>
            {loading ? <SpinnerIcon /> : null}
            {loading ? "Please wait..." : "Resend verification email"}
          </button>
          <button
            className="btn btn-ghost"
            onClick={() => {
              setPendingEmail(null);
              setMode("login");
              setInfo(null);
              setError(null);
            }}
          >
            Back to sign in
          </button>
        </div>
      </div>
    );
  }

  if (challengeToken) {
    return (
      <div className="auth-wrap">
        <div className="auth-card">
          <div className="auth-brand-row">
            <BrandMark size="lg" />
            <div>
              <h1 className="brand auth-brand">DiffMind</h1>
              <p className="auth-tagline">Track pages. Catch changes.</p>
            </div>
          </div>
          <h2 className="auth-title">Two-factor authentication</h2>
          <p className="muted">
            Enter the 6-digit code from your authenticator app, or one of your
            recovery codes.
          </p>
          <form onSubmit={verifyCode} className="form" noValidate>
            <label>
              Authentication code
              <input
                value={code}
                onChange={(e) => setCode(e.target.value)}
                required
                autoFocus
                autoComplete="one-time-code"
                inputMode="numeric"
                placeholder="123456 or XXXX-XXXX"
              />
            </label>
            {error ? (
              <div className="alert error" role="alert">
                {error}
              </div>
            ) : null}
            <button className="btn btn-primary" type="submit" disabled={loading}>
              {loading ? <SpinnerIcon /> : null}
              {loading ? "Please wait..." : "Verify"}
            </button>
            <button
              className="btn btn-ghost"
              type="button"
              onClick={backToPassword}
              disabled={loading}
            >
              Back to sign in
            </button>
          </form>
        </div>
      </div>
    );
  }

  return (
    <div className="auth-wrap">
      <div className="auth-card">
        <div className="auth-brand-row">
          <BrandMark size="lg" />
          <div>
            <h1 className="brand auth-brand">DiffMind</h1>
            <p className="auth-tagline">Track pages. Catch changes.</p>
          </div>
        </div>
        <p className="muted auth-lead">
          Track web page changes, get Telegram alerts and ask AI about the history.
        </p>
        <div className="tabs" role="group" aria-label="Authentication mode">
          <button
            className={mode === "login" ? "tab active" : "tab"}
            aria-pressed={mode === "login"}
            onClick={() => switchMode("login")}
            type="button"
          >
            Sign in
          </button>
          <button
            className={mode === "register" ? "tab active" : "tab"}
            aria-pressed={mode === "register"}
            onClick={() => switchMode("register")}
            type="button"
          >
            Create account
          </button>
        </div>
        <form onSubmit={handleSubmit} className="form" noValidate>
          <label>
            Email
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
              autoComplete="email"
              placeholder="you@example.com"
            />
          </label>
          <PasswordInput
            label="Password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            minLength={8}
            autoComplete={mode === "login" ? "current-password" : "new-password"}
            placeholder="At least 8 characters"
          />
          {error ? (
            <div className="alert error" role="alert">
              {error}
            </div>
          ) : null}
          {info ? (
            <div className="alert success" role="status">
              {info}
            </div>
          ) : null}
          <button className="btn btn-primary" type="submit" disabled={loading}>
            {loading ? <SpinnerIcon /> : null}
            {loading
              ? "Please wait..."
              : mode === "login"
                ? "Sign in"
                : "Register"}
          </button>
          {mode === "login" && features.password_reset_enabled ? (
            <Link className="btn btn-ghost" to="/forgot-password">
              Forgot password?
            </Link>
          ) : null}
          {mode === "login" && passkeysSupported() ? (
            <button
              className="btn"
              type="button"
              onClick={loginWithPasskey}
              disabled={loading || !email}
              title={!email ? "Enter your email first" : undefined}
            >
              Sign in with a passkey
            </button>
          ) : null}
          {needsVerification ? (
            <button
              className="btn btn-ghost"
              type="button"
              onClick={resend}
              disabled={loading || !email}
            >
              Resend verification email
            </button>
          ) : null}
        </form>
      </div>
    </div>
  );
}
