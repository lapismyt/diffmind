import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, errorMessage } from "../api";
import BrandMark from "../components/BrandMark";

type State = "loading" | "success" | "error";

export default function VerifyEmailPage() {
  const [searchParams] = useSearchParams();
  const [state, setState] = useState<State>("loading");
  const [message, setMessage] = useState("Confirming your email address...");
  const started = useRef(false);
  const token = searchParams.get("token");

  useEffect(() => {
    if (started.current) {
      return;
    }
    started.current = true;
    if (!token) {
      setState("error");
      setMessage("The verification link is missing a token.");
      return;
    }
    api<{ verified: boolean }>("/auth/verify-email", {
      method: "POST",
      body: JSON.stringify({ token }),
    })
      .then(() => {
        setState("success");
        setMessage("Your email address has been verified. You can sign in now.");
      })
      .catch((err) => {
        setState("error");
        setMessage(errorMessage(err));
      });
  }, [token]);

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
        <h2 className="auth-title">Email verification</h2>
        {state === "loading" ? (
          <div className="loading-card" role="status" aria-live="polite">
            <span className="spinner" aria-hidden="true" />
            <span className="muted">{message}</span>
          </div>
        ) : null}
        {state === "success" ? (
          <div className="alert success" role="status">
            {message}
          </div>
        ) : null}
        {state === "error" ? (
          <div className="alert error" role="alert">
            {message}
          </div>
        ) : null}
        {state !== "loading" ? (
          <Link className="btn btn-primary" to="/">
            Go to sign in
          </Link>
        ) : null}
      </div>
    </div>
  );
}
