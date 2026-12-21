import { FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api, errorMessage } from "../api";
import BrandMark from "../components/BrandMark";
import type { User } from "../types";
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

  async function login() {
    const result = await api<{ access_token: string }>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    onAuthed(result.access_token);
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
          {info ? <div className="alert success">{info}</div> : null}
          {error ? <div className="alert error">{error}</div> : null}
          <button className="btn btn-primary" onClick={resend} disabled={loading}>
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
        <div className="tabs">
          <button
            className={mode === "login" ? "tab active" : "tab"}
            onClick={() => setMode("login")}
            type="button"
          >
            Sign in
          </button>
          <button
            className={mode === "register" ? "tab active" : "tab"}
            onClick={() => setMode("register")}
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
          <label>
            Password
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              minLength={8}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              placeholder="At least 8 characters"
            />
          </label>
          {error ? <div className="alert error">{error}</div> : null}
          {info ? <div className="alert success">{info}</div> : null}
          <button className="btn btn-primary" type="submit" disabled={loading}>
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
