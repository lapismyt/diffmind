import { errorMessage } from "../api";
import { formatDate } from "../format";
import type { ChangeListItem } from "../types";
import { formatRelative } from "../format";

interface Props {
  items: ChangeListItem[];
  isLoading: boolean;
  isError: boolean;
  isSuccess: boolean;
  error: unknown;
  isFetchNextPageError: boolean;
  isFetchingNextPage: boolean;
  hasNextPage: boolean;
  selectedId: number | null;
  onSelect: (id: number) => void;
  onLoadMore: () => void;
}

export default function ChangeHistoryCard({
  items,
  isLoading,
  isError,
  isSuccess,
  error,
  isFetchNextPageError,
  isFetchingNextPage,
  hasNextPage,
  selectedId,
  onSelect,
  onLoadMore,
}: Props) {
  return (
    <section className="card history-card">
      <div className="row-between">
        <h2>Change history</h2>
        <span className="live-pill" title="Refreshes automatically every 5 seconds">
          <span className="live-dot" aria-hidden="true" />
          Live
        </span>
      </div>
      {isLoading ? (
        <div className="skeleton-stack" role="status" aria-label="Loading changes">
          {[0, 1, 2, 3].map((index) => (
            <div key={index} className="skeleton-row" aria-hidden="true">
              <span className="skeleton skeleton-line" />
              <span className="skeleton skeleton-meta" />
            </div>
          ))}
        </div>
      ) : null}
      {isError && items.length === 0 ? (
        <div className="alert error">{errorMessage(error)}</div>
      ) : null}
      {isSuccess && items.length === 0 ? (
        <p className="muted">
          No changes recorded yet. The first successful check becomes the baseline
          snapshot.
        </p>
      ) : null}
      <div className="history-list" aria-label="Change history">
        {items.map((item) => {
          const active = item.id === selectedId;
          return (
            <button
              key={item.id}
              type="button"
              className={active ? "history-item active" : "history-item"}
              aria-pressed={active}
              onClick={() => onSelect(item.id)}
            >
              <div className="row-between">
                <strong>#{item.id}</strong>
                <time
                  className="muted small"
                  dateTime={item.created_at}
                  title={formatDate(item.created_at)}
                >
                  {formatRelative(item.created_at)}
                </time>
              </div>
              <div className="small muted clamp-2">
                {item.summary || `Diff (${item.diff_length} chars)`}
              </div>
            </button>
          );
        })}
      </div>
      {isFetchNextPageError ? (
        <div className="alert error">
          {errorMessage(error)}{" "}
          <button
            className="btn btn-ghost"
            type="button"
            onClick={onLoadMore}
            disabled={isFetchingNextPage}
          >
            Retry
          </button>
        </div>
      ) : null}
      {hasNextPage ? (
        <div className="row-actions history-more">
          <button
            className="btn"
            type="button"
            onClick={onLoadMore}
            disabled={isFetchingNextPage}
          >
            {isFetchingNextPage ? "Loading older..." : "Load older changes"}
          </button>
        </div>
      ) : null}
      {isSuccess && items.length > 0 && !hasNextPage ? (
        <p className="muted small history-end">All changes loaded.</p>
      ) : null}
    </section>
  );
}
