import { FormEvent, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, errorMessage } from "../api";
import BrandMark from "../components/BrandMark";
import { SpinnerIcon } from "../components/Icons";
import PasswordInput from "../components/PasswordInput";

export default function ResetPasswordPage() {
  const [searchParams] = useSearchParams();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const token = searchParams.get("token");

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (password !== confirm) {
      setError("Passwords do not match.");
      return;
    }
    if (!token) {
      setError("The reset link is missing a token.");
      return;
    }
    setLoading(true);
    try {
      await api<{ reset: boolean }>("/auth/password/reset", {
        method: "POST",
        body: JSON.stringify({ token, new_password: password }),
      });
      setDone(true);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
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
        <h2 className="auth-title">Choose a new password</h2>
        {done ? (
          <div className="alert success" role="status">
            Your password has been reset. All existing sessions were signed out.
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="form" noValidate>
            <PasswordInput
              label="New password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              minLength={8}
              autoComplete="new-password"
              placeholder="At least 8 characters"
            />
            <PasswordInput
              label="Confirm password"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              required
              minLength={8}
              autoComplete="new-password"
              placeholder="Repeat the password"
            />
            {error ? (
              <div className="alert error" role="alert">
                {error}
              </div>
            ) : null}
            <button className="btn btn-primary" type="submit" disabled={loading}>
              {loading ? <SpinnerIcon /> : null}
              {loading ? "Please wait..." : "Reset password"}
            </button>
          </form>
        )}
        <Link className="btn btn-ghost" to="/">
          Back to sign in
        </Link>
      </div>
    </div>
  );
}
