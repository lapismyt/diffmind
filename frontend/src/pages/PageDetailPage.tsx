import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, errorMessage } from "../api";
import ComparisonSettingsCard from "../components/ComparisonSettingsCard";
import ChangeHistoryCard from "../components/ChangeHistoryCard";
import { ArrowLeftIcon, ExternalLinkIcon } from "../components/Icons";
import PageAskCard from "../components/PageAskCard";
import SelectedChangeCard from "../components/SelectedChangeCard";
import PageDetailsCard from "../components/PageDetailsCard";
import PageTagsCard from "../components/PageTagsCard";
import TagChip from "../components/TagChip";
import { useToast } from "../components/Toast";
import { pageLabel } from "../pageLabel";
import type {
  Change,
  ChangeListItem,
  ChangePage,
  Folder,
  Page,
  Tag,
} from "../types";
import { useFeatures } from "../useFeatures";
import { formatDate, formatInterval, formatRelative } from "./DashboardPage";

export default function PageDetailPage() {
  const { pageId } = useParams();
  const id = Number(pageId);
  const queryClient = useQueryClient();
  const features = useFeatures();
  const { notify } = useToast();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [intervalSeconds, setIntervalSeconds] = useState<number | null>(null);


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

  const summarize = useMutation({
    mutationFn: (changeId: number) =>
      api<Change>(`/changes/${changeId}/summarize`, { method: "POST" }),
    onSuccess: (data) => {
      queryClient.setQueryData(["change", data.id], data);
      queryClient.invalidateQueries({ queryKey: ["changes", id] });
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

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
        <PageDetailsCard
          pageId={id}
          page={p}
          folders={folders.data ?? []}
        />
        <ComparisonSettingsCard pageId={id} page={p} />
        <PageTagsCard
          pageId={id}
          page={p}
          tags={tags.data ?? []}
          tagsLoading={tags.isLoading}
        />
      </div>

      <div className="detail-grid">
        <ChangeHistoryCard
          items={changeItems}
          isLoading={changes.isLoading}
          isError={changes.isError}
          isSuccess={changes.isSuccess}
          error={changes.error}
          isFetchNextPageError={changes.isFetchNextPageError}
          isFetchingNextPage={changes.isFetchingNextPage}
          hasNextPage={Boolean(changes.hasNextPage)}
          selectedId={selectedId}
          onSelect={setSelectedId}
          onLoadMore={() => {
            void changes.fetchNextPage();
          }}
        />
        <SelectedChangeCard
          selectedId={selectedId}
          change={change.data}
          isLoading={change.isLoading}
          error={change.error}
          aiEnabled={features.ai_enabled}
          summarizePending={summarize.isPending}
          onSummarize={() => {
            if (selectedId !== null) summarize.mutate(selectedId);
          }}
        />
      </div>

      {features.ai_enabled ? (
        <PageAskCard
          pageId={id}
          semanticSearchEnabled={features.semantic_search_enabled}
        />
      ) : null}
    </div>
  );
}
