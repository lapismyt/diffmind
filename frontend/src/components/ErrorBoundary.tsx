import { Component, ErrorInfo, ReactNode } from "react";
import BrandMark from "./BrandMark";

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
}

export default class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false };

  static getDerivedStateFromError(): State {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Unhandled UI error", error, info);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="auth-wrap">
          <div className="auth-card auth-loading" role="alert">
            <BrandMark size="lg" />
            <h1 className="auth-title">Something went wrong</h1>
            <p className="muted">
              An unexpected interface error occurred. Reload the page to
              continue — your tracked pages are safe.
            </p>
            <button
              className="btn btn-primary"
              type="button"
              onClick={() => window.location.assign("/")}
            >
              Reload DiffMind
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
