import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { FormEvent, useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, errorMessage } from "../api";
import {
  ArrowLeftIcon,
  CheckIcon,
  CopyIcon,
  ExternalLinkIcon,
  InboxIcon,
  SparklesIcon,
} from "../components/Icons";
import TagChip from "../components/TagChip";
import TagPicker from "../components/TagPicker";
import { useToast } from "../components/Toast";
import { pageLabel } from "../pageLabel";
import type {
  AskResponse,
  Change,
  ChangeListItem,
  ChangePage,
  Folder,
  Page,
  Tag,
} from "../types";
import { useFeatures } from "../useFeatures";
import { formatDate, formatInterval, formatRelative } from "./DashboardPage";

const ASK_SUGGESTIONS = [
  "What changed in the last few updates?",
  "Summarize the most important changes.",
  "What is the most recent change?",
];

function DiffView({ diff }: { diff: string }) {
  const [copied, setCopied] = useState(false);

  if (!diff) {
    return <div className="muted">Empty diff</div>;
  }
  const lines = diff.split("\n");
  let added = 0;
  let removed = 0;
  for (const line of lines) {
    if (line.startsWith("+") && !line.startsWith("+++")) added++;
    else if (line.startsWith("-") && !line.startsWith("---")) removed++;
  }

  async function copyDiff() {
    try {
      await navigator.clipboard.writeText(diff);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard access can be denied; the text remains selectable.
    }
  }

  return (
    <div className="diff-view">
      <div className="diff-toolbar">
        <div className="diff-stats" aria-label="Diff statistics">
          <span className="diff-stat diff-stat-add">+{added} added</span>
          <span className="diff-stat diff-stat-del">−{removed} removed</span>
        </div>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={copyDiff}
        >
          {copied ? <CheckIcon /> : <CopyIcon />}
          {copied ? "Copied" : "Copy diff"}
        </button>
      </div>
      <pre className="diff">
        {lines.map((line, index) => {
          let cls = "diff-line";
          if (line.startsWith("+") && !line.startsWith("+++")) cls += " diff-add";
          else if (line.startsWith("-") && !line.startsWith("---")) cls += " diff-del";
          else if (line.startsWith("@@")) cls += " diff-hunk";
          else if (line.startsWith("---") || line.startsWith("+++") || line.startsWith("diff "))
            cls += " diff-meta";
          return (
            <span key={index} className={cls}>
              {line || " "}
              {"\n"}
            </span>
          );
        })}
      </pre>
    </div>
  );
}

export default function PageDetailPage() {
  const { pageId } = useParams();
  const id = Number(pageId);
  const queryClient = useQueryClient();
  const features = useFeatures();
  const { notify } = useToast();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<string | null>(null);
  const [intervalSeconds, setIntervalSeconds] = useState<number | null>(null);
  const [selectorInput, setSelectorInput] = useState("");
  const [ignoreInput, setIgnoreInput] = useState("");
  const [selectedTagIds, setSelectedTagIds] = useState<number[]>([]);
  const [displayNameInput, setDisplayNameInput] = useState("");
  const [folderIdInput, setFolderIdInput] = useState("");


  const page = useQuery<Page>({
    queryKey: ["page", id],
    queryFn: () => api<Page>(`/pages/${id}`),
    refetchInterval: 5000,
    enabled: Number.isFinite(id),
  });

  const tags = useQuery<Tag[]>({
    queryKey: ["tags"],
    queryFn: () => api<Tag[]>("/tags"),
    enabled: Number.isFinite(id),
  });
  const folders = useQuery<Folder[]>({
    queryKey: ["folders"],
    queryFn: () => api<Folder[]>("/folders"),
    enabled: Number.isFinite(id),
  });

  const changes = useInfiniteQuery({
    queryKey: ["changes", id],
    queryFn: ({ pageParam }) => {
      const params = new URLSearchParams({ limit: "50" });
      if (pageParam) params.set("before", pageParam);
      return api<ChangePage>(`/pages/${id}/changes?${params.toString()}`);
    },
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
    refetchInterval: 5000,
    enabled: Number.isFinite(id),
  });

  const changeItems = useMemo(() => {
    const seen = new Set<number>();
    const items: ChangeListItem[] = [];
    for (const page of changes.data?.pages ?? []) {
      for (const item of page.items) {
        if (!seen.has(item.id)) {
          seen.add(item.id);
          items.push(item);
        }
      }
    }
    return items;
  }, [changes.data]);

  useEffect(() => {
    setSelectedId(null);
  }, [id]);

  useEffect(() => {
    if (selectedId === null && changeItems.length > 0) {
      setSelectedId(changeItems[0].id);
    }
  }, [changeItems, selectedId]);

  useEffect(() => {
    if (page.data) {
      setIntervalSeconds(page.data.interval_seconds);
      setSelectorInput(page.data.selector ?? "");
      setIgnoreInput((page.data.ignore_patterns ?? []).join("\n"));
      setSelectedTagIds((page.data.tags ?? []).map((tag) => tag.id));
      setDisplayNameInput(page.data.display_name ?? "");
      setFolderIdInput(
        page.data.folder ? String(page.data.folder.id) : "",
      );
    }
    // Only initialize inputs when loading a different page, not on background polling.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page.data?.id]);

  const change = useQuery<Change>({
    queryKey: ["change", selectedId],
    queryFn: () => api<Change>(`/changes/${selectedId}`),
    enabled: selectedId !== null,
  });

  const checkNow = useMutation({
    mutationFn: () => api(`/pages/${id}/check`, { method: "POST" }),
    onSuccess: () => {
      notify("Check queued. History refreshes automatically.");
      setTimeout(() => {
        queryClient.invalidateQueries({ queryKey: ["page", id] });
        queryClient.invalidateQueries({ queryKey: ["changes", id] });
      }, 1500);
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const toggleActive = useMutation({
    mutationFn: (isActive: boolean) =>
      api<Page>(`/pages/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: isActive }),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["page", id], data);
      queryClient.invalidateQueries({ queryKey: ["pages"] });
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const toggleNotify = useMutation({
    mutationFn: (enabled: boolean) =>
      api<Page>(`/pages/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ notify_enabled: enabled }),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["page", id], data);
      queryClient.invalidateQueries({ queryKey: ["pages"] });
      notify(
        data.notify_enabled
          ? "Page notifications enabled. Only new changes will notify."
          : "Page notifications muted. Pending changes were suppressed.",
        "success",
      );
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const saveInterval = useMutation({
    mutationFn: (seconds: number) =>
      api<Page>(`/pages/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ interval_seconds: seconds }),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["page", id], data);
      notify("Schedule updated.", "success");
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const saveComparison = useMutation({
    mutationFn: () =>
      api<Page>(`/pages/${id}`, {
        method: "PATCH",
        body: JSON.stringify({
          selector: selectorInput.trim() || null,
          ignore_patterns: ignoreInput
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean),
        }),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["page", id], data);
      notify("Selector and ignore patterns updated.", "success");
      queryClient.invalidateQueries({ queryKey: ["pages"] });
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const saveTags = useMutation({
    mutationFn: () =>
      api<Page>(`/pages/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ tag_ids: selectedTagIds }),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["page", id], data);
      notify("Tags updated.", "success");
      queryClient.invalidateQueries({ queryKey: ["pages"] });
      queryClient.invalidateQueries({ queryKey: ["tags"] });
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const saveDetails = useMutation({
    mutationFn: () =>
      api<Page>(`/pages/${id}`, {
        method: "PATCH",
        body: JSON.stringify({
          display_name: displayNameInput.trim() || null,
          folder_id: folderIdInput ? Number(folderIdInput) : null,
        }),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["page", id], data);
      notify("Page details updated.", "success");
      queryClient.invalidateQueries({ queryKey: ["pages"] });
      queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const summarize = useMutation({
    mutationFn: (changeId: number) =>
      api<Change>(`/changes/${changeId}/summarize`, { method: "POST" }),
    onSuccess: (data) => {
      queryClient.setQueryData(["change", data.id], data);
      queryClient.invalidateQueries({ queryKey: ["changes", id] });
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const ask = useMutation({
    mutationFn: (q: string) =>
      api<AskResponse>(`/pages/${id}/ask`, {
        method: "POST",
        body: JSON.stringify({ question: q }),
      }),
    onSuccess: (data) => setAnswer(data.answer),
    onError: (err) => notify(errorMessage(err), "error"),
  });

  function handleAsk(event: FormEvent) {
    event.preventDefault();
    if (!question.trim()) return;
    setAnswer(null);
    ask.mutate(question.trim());
  }

  if (page.isLoading) {
    return (
      <div className="stack" role="status" aria-label="Loading page">
        <div className="card skeleton-card" aria-hidden="true">
          <span className="skeleton skeleton-title" />
          <span className="skeleton skeleton-line" />
          <span className="skeleton skeleton-meta" />
        </div>
        <div className="card skeleton-card" aria-hidden="true">
          <span className="skeleton skeleton-line" />
          <span className="skeleton skeleton-meta" />
        </div>
      </div>
    );
  }
  if (page.error || !page.data) {
    return (
      <div className="stack">
        <div className="alert error" role="alert">
          {page.error ? errorMessage(page.error) : "Page not found"}
        </div>
        <Link to="/" className="btn">
          <ArrowLeftIcon /> Back to dashboard
        </Link>
      </div>
    );
  }

  const p = page.data;

  const detailsDirty =
    displayNameInput.trim() !== (p.display_name ?? "") ||
    folderIdInput !== (p.folder ? String(p.folder.id) : "");
  const normalizedIgnore = ignoreInput
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .join("\n");
  const comparisonDirty =
    selectorInput.trim() !== (p.selector ?? "") ||
    normalizedIgnore !== (p.ignore_patterns ?? []).join("\n");
  const savedTagIds = [...(p.tags ?? []).map((tag) => tag.id)].sort().join(",");
  const editedTagIds = [...selectedTagIds].sort().join(",");
  const tagsDirty = savedTagIds !== editedTagIds;

  return (
    <div className="stack page-detail">
      <div>
        <Link to="/" className="back-link">
          <ArrowLeftIcon /> All trackers
        </Link>
      </div>

      <section className="card detail-hero">
        <div className="page-head">
          <div className="grow">
            <span className="eyebrow">Tracked page</span>
            <h1 className="page-h1">{pageLabel(p)}</h1>
            <a
              href={p.url}
              target="_blank"
              rel="noreferrer"
              className="muted small break-all page-url page-url-link"
            >
              {p.url}
              <ExternalLinkIcon />
            </a>
            {p.selector ? (
              <div className="muted small page-detail-line">Selector: {p.selector}</div>
            ) : null}
            {p.folder || p.tags.length > 0 ? (
              <div className="tag-row">
                {p.folder ? (
                  <span className="folder-chip">{p.folder.name}</span>
                ) : null}
                {p.tags.map((tag) => (
                  <TagChip key={tag.id} tag={tag} />
                ))}
              </div>
            ) : null}
          </div>
          <div className="badge-row">
            <span className={`badge ${p.is_active ? "ok" : "paused"}`}>
              {p.is_active ? "active" : "paused"}
            </span>
            {!p.notify_enabled ? <span className="badge paused">muted</span> : null}
          </div>
        </div>

        <div className="meta-grid">
          <div>
            <span className="muted small">Last checked</span>
            <div>
              <time
                dateTime={p.last_checked_at ?? undefined}
                title={formatDate(p.last_checked_at)}
              >
                {formatRelative(p.last_checked_at)}
              </time>
            </div>
          </div>
          <div>
            <span className="muted small">Next check</span>
            <div>
              <time
                dateTime={p.next_check_at ?? undefined}
                title={formatDate(p.next_check_at)}
              >
                {formatRelative(p.next_check_at)}
              </time>
            </div>
          </div>
          <div>
            <span className="muted small">Interval</span>
            <div>{formatInterval(p.interval_seconds)}</div>
          </div>
          <div>
            <span className="muted small">Status</span>
            <div className={p.last_status === "error" ? "text-error" : ""}>
              {p.last_status || "pending"}
            </div>
          </div>
          <div>
            <span className="muted small">Notifications</span>
            <div>{p.notify_enabled ? "enabled" : "muted"}</div>
          </div>
        </div>
        {p.last_error ? <div className="alert error small">Last error: {p.last_error}</div> : null}
        {p.baseline_reset_pending ? (
          <div className="alert info small">
            Comparison settings changed. The next check will store a new baseline
            snapshot without reporting a change.
          </div>
        ) : null}

        <div className="row-actions toolbar">
          <button
            className="btn btn-primary"
            onClick={() => checkNow.mutate()}
            disabled={checkNow.isPending || !p.is_active}
            title={p.is_active ? undefined : "Resume the page to run a check"}
          >
            Check now
          </button>
          <button
            className="btn"
            onClick={() => toggleActive.mutate(!p.is_active)}
            disabled={toggleActive.isPending}
          >
            {p.is_active ? "Pause" : "Resume"}
          </button>
          <button
            className="btn"
            onClick={() => toggleNotify.mutate(!p.notify_enabled)}
            disabled={toggleNotify.isPending}
          >
            {p.notify_enabled ? "Mute notifications" : "Unmute notifications"}
          </button>
          <span className="toolbar-divider" aria-hidden="true" />
          <label className="inline-field">
            Interval
            <select
              value={intervalSeconds ?? p.interval_seconds}
              onChange={(e) => setIntervalSeconds(Number(e.target.value))}
            >
              <option value={300}>5 minutes</option>
              <option value={900}>15 minutes</option>
              <option value={3600}>1 hour</option>
              <option value={21600}>6 hours</option>
              <option value={86400}>24 hours</option>
            </select>
          </label>
          <button
            className="btn"
            onClick={() => intervalSeconds && saveInterval.mutate(intervalSeconds)}
            disabled={saveInterval.isPending || intervalSeconds === p.interval_seconds}
          >
            Save schedule
          </button>
        </div>
      </section>

      <div className="settings-grid">
        <section className="card">
          <h2>Page details</h2>
          <p className="muted section-subtitle">
            Rename the page for notifications, summaries and Q&amp;A, and put it in
            one optional folder.
          </p>
          <form
            className="form"
            onSubmit={(event) => {
              event.preventDefault();
              saveDetails.mutate();
            }}
          >
            <label>
              Display name
              <input
                value={displayNameInput}
                onChange={(e) => setDisplayNameInput(e.target.value)}
                maxLength={200}
                placeholder={p.title || "Pricing page"}
              />
            </label>
            <label>
              Folder
              <select
                value={folderIdInput}
                onChange={(e) => setFolderIdInput(e.target.value)}
              >
                <option value="">No folder</option>
                {folders.data?.map((folder) => (
                  <option key={folder.id} value={folder.id}>
                    {folder.name}
                  </option>
                ))}
              </select>
            </label>
            <div className="row-actions">
              <button
                className="btn btn-primary"
                type="submit"
                disabled={saveDetails.isPending || !detailsDirty}
                title={!detailsDirty ? "No unsaved changes" : undefined}
              >
                {saveDetails.isPending ? "Saving..." : "Save page details"}
              </button>
            </div>
          </form>
        </section>

        <section className="card">
          <h2>Comparison settings</h2>
          <p className="muted section-subtitle">
            Limit the watched area with a CSS selector and drop noisy lines with
            regular expressions (one pattern per line).
          </p>
          <form
            className="form"
            onSubmit={(event) => {
              event.preventDefault();
              saveComparison.mutate();
            }}
          >
            <label>
              CSS selector
              <input
                value={selectorInput}
                onChange={(e) => setSelectorInput(e.target.value)}
                placeholder="#content or .price"
              />
            </label>
            <label>
              Ignore patterns
              <textarea
                value={ignoreInput}
                onChange={(e) => setIgnoreInput(e.target.value)}
                rows={3}
                placeholder={"^Updated:.*\n\\d{4}-\\d{2}-\\d{2}"}
              />
            </label>
            <div className="row-actions">
              <button
                className="btn btn-primary"
                type="submit"
                disabled={saveComparison.isPending || !comparisonDirty}
                title={!comparisonDirty ? "No unsaved changes" : undefined}
              >
                {saveComparison.isPending ? "Saving..." : "Save comparison settings"}
              </button>
            </div>
          </form>
        </section>

        <section className="card">
          <h2>Tags</h2>
          <p className="muted section-subtitle">
            Group this page with tags. Tags are created and renamed from the dashboard.
          </p>
          <TagPicker
            tags={tags.data ?? []}
            selected={selectedTagIds}
            onChange={setSelectedTagIds}
            emptyText="No tags yet. Create tags from the dashboard."
          />
          <div className="row-actions">
            <button
              className="btn btn-primary"
              type="button"
              onClick={() => saveTags.mutate()}
              disabled={saveTags.isPending || tags.isLoading || !tagsDirty}
              title={!tagsDirty ? "No unsaved changes" : undefined}
            >
              {saveTags.isPending ? "Saving..." : "Save tags"}
            </button>
          </div>
        </section>
      </div>

      <div className="detail-grid">
        <section className="card history-card">
          <div className="row-between">
            <h2>Change history</h2>
            <span className="live-pill" title="Refreshes automatically every 5 seconds">
              <span className="live-dot" aria-hidden="true" />
              Live
            </span>
          </div>
          {changes.isLoading ? (
            <div className="skeleton-stack" role="status" aria-label="Loading changes">
              {[0, 1, 2, 3].map((index) => (
                <div key={index} className="skeleton-row" aria-hidden="true">
                  <span className="skeleton skeleton-line" />
                  <span className="skeleton skeleton-meta" />
                </div>
              ))}
            </div>
          ) : null}
          {changes.isError && changeItems.length === 0 ? (
            <div className="alert error">{errorMessage(changes.error)}</div>
          ) : null}
          {changes.isSuccess && changeItems.length === 0 ? (
            <p className="muted">
              No changes recorded yet. The first successful check becomes the baseline snapshot.
            </p>
          ) : null}
          <div className="history-list" aria-label="Change history">
            {changeItems.map((item) => {
              const active = item.id === selectedId;
              return (
                <button
                  key={item.id}
                  type="button"
                  className={active ? "history-item active" : "history-item"}
                  aria-pressed={active}
                  onClick={() => setSelectedId(item.id)}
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
          {changes.isFetchNextPageError ? (
            <div className="alert error">
              {errorMessage(changes.error)}{" "}
              <button
                className="btn btn-ghost"
                type="button"
                onClick={() => changes.fetchNextPage()}
                disabled={changes.isFetchingNextPage}
              >
                Retry
              </button>
            </div>
          ) : null}
          {changes.hasNextPage ? (
            <div className="row-actions history-more">
              <button
                className="btn"
                type="button"
                onClick={() => changes.fetchNextPage()}
                disabled={changes.isFetchingNextPage}
              >
                {changes.isFetchingNextPage ? "Loading older..." : "Load older changes"}
              </button>
            </div>
          ) : null}
          {changes.isSuccess && changeItems.length > 0 && !changes.hasNextPage ? (
            <p className="muted small history-end">All changes loaded.</p>
          ) : null}
        </section>

        <section className="card change-card">
          <div className="row-between">
            <h2>Selected change</h2>
            {selectedId !== null && features.ai_enabled ? (
              <button
                className="btn"
                onClick={() => summarize.mutate(selectedId)}
                disabled={summarize.isPending}
              >
                {summarize.isPending ? "Summarizing..." : "AI summary"}
              </button>
            ) : null}
          </div>
          {change.isLoading ? (
            <div className="skeleton-stack" role="status" aria-label="Loading change">
              <span className="skeleton skeleton-line" aria-hidden="true" />
              <span className="skeleton skeleton-meta" aria-hidden="true" />
              <span className="skeleton skeleton-block" aria-hidden="true" />
            </div>
          ) : null}
          {change.error ? <div className="alert error">{errorMessage(change.error)}</div> : null}
          {change.data ? (
            <>
              <div className="change-meta muted small">
                Change at {formatDate(change.data.created_at)}
              </div>
              {change.data.summary ? (
                <div className="summary-box">
                  <div className="box-label">AI summary</div>
                  <div>{change.data.summary}</div>
                </div>
              ) : null}
              <DiffView diff={change.data.diff} />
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
      </div>

      {features.ai_enabled ? (
        <section className="card ask-card">
          <h2>Ask AI about this page</h2>
          <p className="muted section-subtitle">
            {features.semantic_search_enabled
              ? "The assistant finds the most relevant moments in this page's history."
              : "The assistant answers using the recorded change history of this page."}
          </p>
          <div className="prompt-suggestions" aria-label="Suggested questions">
            {ASK_SUGGESTIONS.map((suggestion) => (
              <button
                key={suggestion}
                type="button"
                className="suggestion-chip"
                onClick={() => setQuestion(suggestion)}
              >
                <SparklesIcon />
                {suggestion}
              </button>
            ))}
          </div>
          <form className="form" onSubmit={handleAsk}>
            <textarea
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              rows={3}
              placeholder="What changed in the last few updates?"
            />
            <button className="btn btn-primary" type="submit" disabled={ask.isPending}>
              {ask.isPending ? "Thinking..." : "Ask"}
            </button>
          </form>
          {answer ? <div className="answer-box">{answer}</div> : null}
        </section>
      ) : null}
    </div>
  );
}
