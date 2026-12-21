import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import {
  Link,
  Navigate,
  NavLink,
  Outlet,
  Route,
  Routes,
  useLocation,
} from "react-router-dom";
import { api, getToken, refreshAccessToken, setToken } from "./api";
import BrandMark from "./components/BrandMark";
import AuthPage from "./pages/AuthPage";
import DashboardPage from "./pages/DashboardPage";
import ForgotPasswordPage from "./pages/ForgotPasswordPage";
import PageDetailPage from "./pages/PageDetailPage";
import ResetPasswordPage from "./pages/ResetPasswordPage";
import SettingsPage from "./pages/SettingsPage";
import VerifyEmailPage from "./pages/VerifyEmailPage";
import type { User } from "./types";

function Shell() {
  const me = useQuery<User>({
    queryKey: ["me"],
    queryFn: () => api<User>("/users/me"),
  });

  async function handleLogout() {
    try {
      await api<void>("/auth/logout", { method: "POST" });
    } catch {
      // Clear the local session even if the server call failed.
    }
    setToken(null);
    window.dispatchEvent(new Event("diffmind:unauthorized"));
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar-inner">
          <Link to="/" className="brand">
            <BrandMark />
            <span className="brand-text">DiffMind</span>
          </Link>
          <nav className="nav" aria-label="Main navigation">
            <NavLink
              to="/"
              end
              className={({ isActive }) => (isActive ? "nav-link active" : "nav-link")}
            >
              Dashboard
            </NavLink>
            <NavLink
              to="/settings"
              className={({ isActive }) => (isActive ? "nav-link active" : "nav-link")}
            >
              Settings
            </NavLink>
          </nav>
          <div className="topbar-right">
            {me.data ? (
              <span className="user-pill" title={me.data.email}>
                <span className="status-dot" aria-hidden="true" />
                <span className="user-email">{me.data.email}</span>
              </span>
            ) : null}
            <button className="btn btn-ghost btn-sm" onClick={handleLogout}>
              Log out
            </button>
          </div>
        </div>
      </header>
      <main className="container">
        <Outlet />
      </main>
    </div>
  );
}

export default function App() {
  const [token, setTokenState] = useState<string | null>(getToken());
  const [bootstrapping, setBootstrapping] = useState(true);
  const location = useLocation();

  useEffect(() => {
    const handler = () => {
      setTokenState(null);
    };
    window.addEventListener("diffmind:unauthorized", handler);
    return () => window.removeEventListener("diffmind:unauthorized", handler);
  }, []);

  useEffect(() => {
    let cancelled = false;
    refreshAccessToken().then((newToken) => {
      if (cancelled) {
        return;
      }
      setTokenState(newToken);
      setBootstrapping(false);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  if (location.pathname === "/verify-email") {
    return <VerifyEmailPage />;
  }
  if (location.pathname === "/forgot-password") {
    return <ForgotPasswordPage />;
  }
  if (location.pathname === "/reset-password") {
    return <ResetPasswordPage />;
  }

  if (bootstrapping) {
    return (
      <div className="auth-wrap">
        <div className="auth-card auth-loading">
          <BrandMark size="lg" />
          <p className="muted">Loading...</p>
        </div>
      </div>
    );
  }

  if (!token) {
    return (
      <AuthPage
        onAuthed={(newToken) => {
          setToken(newToken);
          setTokenState(newToken);
        }}
      />
    );
  }

  return (
    <Routes>
      <Route element={<Shell />}>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/pages/:pageId" element={<PageDetailPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
