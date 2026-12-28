import { errorMessage } from "../api";
import { formatDate } from "../format";
import type { Change } from "../types";
import DiffView from "./DiffView";
import { InboxIcon } from "./Icons";

interface Props {
  selectedId: number | null;
  change: Change | undefined;
  isLoading: boolean;
  error: unknown;
  aiEnabled: boolean;
  summarizePending: boolean;
  onSummarize: () => void;
}

export default function SelectedChangeCard({
  selectedId,
  change,
  isLoading,
  error,
  aiEnabled,
  summarizePending,
  onSummarize,
}: Props) {
  return (
    <section className="card change-card">
      <div className="row-between">
        <h2>Selected change</h2>
        {selectedId !== null && aiEnabled ? (
          <button className="btn" onClick={onSummarize} disabled={summarizePending}>
            {summarizePending ? "Summarizing..." : "AI summary"}
          </button>
        ) : null}
      </div>
      {isLoading ? (
        <div className="skeleton-stack" role="status" aria-label="Loading change">
          <span className="skeleton skeleton-line" aria-hidden="true" />
          <span className="skeleton skeleton-meta" aria-hidden="true" />
          <span className="skeleton skeleton-block" aria-hidden="true" />
        </div>
      ) : null}
      {error ? <div className="alert error">{errorMessage(error)}</div> : null}
      {change ? (
        <>
          <div className="change-meta muted small">
            Change at {formatDate(change.created_at)}
          </div>
          {change.summary ? (
            <div className="summary-box">
              <div className="box-label">AI summary</div>
              <div>{change.summary}</div>
            </div>
          ) : null}
          <DiffView diff={change.diff} />
        </>
      ) : selectedId === null ? (
        <div className="empty-state compact">
          <span className="empty-icon" aria-hidden="true">
            <InboxIcon />
          </span>
          <p>Select a change from the history.</p>
        </div>
      ) : null}
    </section>
  );
}
