import { FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { api, errorMessage } from "../api";
import BrandMark from "../components/BrandMark";
import { SpinnerIcon } from "../components/Icons";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await api<{ accepted: boolean }>("/auth/password/forgot", {
        method: "POST",
        body: JSON.stringify({ email }),
      });
      setSent(true);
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
        <h2 className="auth-title">Reset password</h2>
        {sent ? (
          <div className="alert success" role="status">
            If an account exists for that address, a password reset email is on
            its way. Check your inbox and spam folder.
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="form" noValidate>
            <p className="muted">
              Enter your account email and we will send a reset link.
            </p>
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
            {error ? (
              <div className="alert error" role="alert">
                {error}
              </div>
            ) : null}
            <button className="btn btn-primary" type="submit" disabled={loading}>
              {loading ? <SpinnerIcon /> : null}
              {loading ? "Please wait..." : "Send reset link"}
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
