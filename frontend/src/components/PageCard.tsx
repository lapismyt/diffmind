import { Link } from "react-router-dom";
import { formatDate, formatInterval, formatRelative } from "../format";
import { pageLabel } from "../pageLabel";
import type { Page } from "../types";
import TagChip from "./TagChip";

interface Props {
  page: Page;
  selected: boolean;
  checkPending: boolean;
  toggleNotifyPending: boolean;
  onToggleSelect: () => void;
  onCheckNow: () => void;
  onToggleNotify: () => void;
  onRename: () => void;
  onDelete: () => void;
}

export default function PageCard({
  page,
  selected,
  checkPending,
  toggleNotifyPending,
  onToggleSelect,
  onCheckNow,
  onToggleNotify,
  onRename,
  onDelete,
}: Props) {
  return (
      <article
        key={page.id}
        className={`card page-card${
          page.last_status === "error"
            ? " has-error"
            : !page.is_active
              ? " is-paused"
              : ""
        }${!page.notify_enabled ? " is-muted" : ""}`}
      >
        <div className="page-head">
          <label className="page-select">
            <input
              type="checkbox"
              checked={selected}
              onChange={() => onToggleSelect()}
              aria-label={`Select ${pageLabel(page)}`}
            />
          </label>
          <div className="grow">
            <Link to={`/pages/${page.id}`} className="page-title">
              {pageLabel(page)}
            </Link>
            <div className="muted small break-all page-url">{page.url}</div>
            {page.selector ? (
              <div className="muted small page-detail-line">
                Selector: {page.selector}
              </div>
            ) : null}
            {page.ignore_patterns.length > 0 ? (
              <div className="muted small page-detail-line">
                Ignore patterns: {page.ignore_patterns.length}
              </div>
            ) : null}
            {page.folder || page.tags.length > 0 ? (
              <div className="tag-row">
                {page.folder ? (
                  <span className="folder-chip">{page.folder.name}</span>
                ) : null}
                {page.tags.map((tag) => (
                  <TagChip key={tag.id} tag={tag} />
                ))}
              </div>
            ) : null}
          </div>
          <div className="badge-row">
            <span className={`badge ${page.is_active ? "ok" : "paused"}`}>
              {page.is_active ? "active" : "paused"}
            </span>
            {!page.notify_enabled ? (
              <span className="badge paused">muted</span>
            ) : null}
          </div>
        </div>
        <div className="meta-grid">
          <div>
            <span className="muted small">Last checked</span>
            <div>
              <time
                dateTime={page.last_checked_at ?? undefined}
                title={formatDate(page.last_checked_at)}
              >
                {formatRelative(page.last_checked_at)}
              </time>
            </div>
          </div>
          <div>
            <span className="muted small">Last change</span>
            <div>
              <time
                dateTime={page.last_change_at ?? undefined}
                title={formatDate(page.last_change_at)}
              >
                {formatRelative(page.last_change_at)}
              </time>
            </div>
          </div>
          <div>
            <span className="muted small">Interval</span>
            <div>{formatInterval(page.interval_seconds)}</div>
          </div>
          <div>
            <span className="muted small">Status</span>
            <div className={page.last_status === "error" ? "text-error" : ""}>
              {page.last_status || "pending"}
            </div>
          </div>
        </div>
        {page.last_error ? (
          <div className="alert error small">Last error: {page.last_error}</div>
        ) : null}
        <div className="row-actions card-actions">
          <Link className="btn btn-primary btn-sm" to={`/pages/${page.id}`}>
            History
          </Link>
          <button
            className="btn btn-sm"
            onClick={() => onCheckNow()}
            disabled={checkPending || !page.is_active}
            title={page.is_active ? undefined : "Resume the page to run a check"}
          >
            Check now
          </button>
          <button
            className="btn btn-sm"
            onClick={() => onToggleNotify()}
            disabled={toggleNotifyPending}
          >
            {page.notify_enabled ? "Mute" : "Unmute"}
          </button>
          <button
            className="btn btn-sm"
            onClick={() => onRename()}
          >
            Rename
          </button>
          <button
            className="btn btn-sm btn-danger"
            onClick={() => onDelete()}
          >
            Delete
          </button>
        </div>
      </article>
  );
}
