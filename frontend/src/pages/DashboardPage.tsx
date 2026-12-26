import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, errorMessage } from "../api";
import { ConfirmDialog, PromptDialog } from "../components/Dialog";
import {
  CloseIcon,
  InboxIcon,
  PlusIcon,
  SearchIcon,
} from "../components/Icons";
import TagChip from "../components/TagChip";
import TagPicker from "../components/TagPicker";
import { useToast } from "../components/Toast";
import { pageLabel } from "../pageLabel";
import type {
  Folder,
  Page,
  Tag,
  TagColor,
  TelegramLink,
  User,
} from "../types";
import { TAG_COLORS } from "../types";
import { useFeatures } from "../useFeatures";

export function formatDate(value: string | null | undefined): string {
  if (!value) return "never";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZoneName: "short",
  });
}

export function formatRelative(value: string | null | undefined): string {
  if (!value) return "never";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const diffMs = date.getTime() - Date.now();
  if (Math.abs(diffMs) < 60_000) return "just now";
  const formatter = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  const units: [Intl.RelativeTimeFormatUnit, number][] = [
    ["year", 31_536_000_000],
    ["month", 2_592_000_000],
    ["day", 86_400_000],
    ["hour", 3_600_000],
    ["minute", 60_000],
  ];
  for (const [unit, ms] of units) {
    if (Math.abs(diffMs) >= ms) {
      return formatter.format(Math.round(diffMs / ms), unit);
    }
  }
  return "just now";
}

export function formatInterval(seconds: number): string {
  if (seconds % 86400 === 0) return `${seconds / 86400}d`;
  if (seconds % 3600 === 0) return `${seconds / 3600}h`;
  if (seconds % 60 === 0) return `${seconds / 60}m`;
  return `${seconds}s`;
}

const SORT_OPTIONS = [
  { value: "created:desc", label: "Newest first", sort: "created", order: "desc" },
  { value: "created:asc", label: "Oldest first", sort: "created", order: "asc" },
  {
    value: "last_checked:desc",
    label: "Recently checked",
    sort: "last_checked",
    order: "desc",
  },
  {
    value: "last_change:desc",
    label: "Recently changed",
    sort: "last_change",
    order: "desc",
  },
] as const;

const STATUS_VALUES = ["active", "paused", "error"];

function colorLabel(color: TagColor): string {
  return color.charAt(0).toUpperCase() + color.slice(1);
}

export default function DashboardPage() {
  const queryClient = useQueryClient();
  const features = useFeatures();
  const { notify } = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const [url, setUrl] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [selector, setSelector] = useState("");
  const [ignorePatterns, setIgnorePatterns] = useState("");
  const [intervalSeconds, setIntervalSeconds] = useState(3600);
  const [selectedCreateTagIds, setSelectedCreateTagIds] = useState<number[]>([]);
  const [selectedCreateFolderId, setSelectedCreateFolderId] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [telegramLink, setTelegramLink] = useState<TelegramLink | null>(null);
  const [showTagManager, setShowTagManager] = useState(false);
  const [tagName, setTagName] = useState("");
  const [tagColor, setTagColor] = useState<TagColor>("blue");
  const [editingTagId, setEditingTagId] = useState<number | null>(null);
  const [tagError, setTagError] = useState<string | null>(null);
  const [showFolderManager, setShowFolderManager] = useState(false);
  const [folderName, setFolderName] = useState("");
  const [editingFolderId, setEditingFolderId] = useState<number | null>(null);
  const [folderError, setFolderError] = useState<string | null>(null);
  const [selectedPageIds, setSelectedPageIds] = useState<number[]>([]);
  const [pendingConfirm, setPendingConfirm] = useState<{
    title: string;
    message: string;
    confirmLabel: string;
    danger?: boolean;
    action: () => void;
  } | null>(null);
  const [renameTarget, setRenameTarget] = useState<Page | null>(null);

  const q = searchParams.get("q") ?? "";
  const selectedTagIds = Array.from(
    new Set(
      searchParams
        .getAll("tag")
        .map((value) => Number(value))
        .filter((value) => Number.isInteger(value) && value > 0),
    ),
  );
  const rawStatus = searchParams.get("status") ?? "";
  const status = STATUS_VALUES.includes(rawStatus) ? rawStatus : "";
  const rawFolder = searchParams.get("folder") ?? "";
  const folderFilter =
    rawFolder === "none" || /^[1-9]\d*$/.test(rawFolder) ? rawFolder : "";
  const rawSort = searchParams.get("sort") ?? "created";
  const rawOrder = searchParams.get("order") ?? "desc";
  const sortOption =
    SORT_OPTIONS.find(
      (option) => option.sort === rawSort && option.order === rawOrder,
    ) ?? SORT_OPTIONS[0];
  const sortKey = sortOption.value;
  const hasFilters = Boolean(
    q.trim() ||
    selectedTagIds.length > 0 ||
    folderFilter ||
    status ||
    sortKey !== "created:desc",
  );
  const [searchInput, setSearchInput] = useState(q);
  const searchRef = useRef<HTMLInputElement>(null);
  const selectAllRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    function handleSearchShortcut(event: KeyboardEvent) {
      if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) {
        return;
      }
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      event.preventDefault();
      searchRef.current?.focus();
    }
    window.addEventListener("keydown", handleSearchShortcut);
    return () => window.removeEventListener("keydown", handleSearchShortcut);
  }, []);

  useEffect(() => {
    setSearchInput(q);
  }, [q]);

  function updateParams(mutator: (params: URLSearchParams) => void) {
    setSearchParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        mutator(next);
        return next;
      },
      { replace: true },
    );
  }

  useEffect(() => {
    const trimmed = searchInput.trim();
    if (trimmed === q) return;
    const timer = window.setTimeout(() => {
      updateParams((params) => {
        if (trimmed) params.set("q", trimmed);
        else params.delete("q");
      });
    }, 300);
    return () => window.clearTimeout(timer);
    // updateParams only uses stable setSearchParams.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchInput, q, setSearchParams]);

  function toggleTagFilter(tagId: number) {
    updateParams((params) => {
      const current = new Set(
        params
          .getAll("tag")
          .map((value) => Number(value))
          .filter((value) => Number.isInteger(value) && value > 0),
      );
      if (current.has(tagId)) current.delete(tagId);
      else current.add(tagId);
      params.delete("tag");
      for (const id of current) params.append("tag", String(id));
    });
  }

  function clearTagFilter() {
    updateParams((params) => params.delete("tag"));
  }

  function clearFilters() {
    setSearchInput("");
    setSearchParams({}, { replace: true });
  }

  const tags = useQuery<Tag[]>({
    queryKey: ["tags"],
    queryFn: () => api<Tag[]>("/tags"),
  });
  const folders = useQuery<Folder[]>({
    queryKey: ["folders"],
    queryFn: () => api<Folder[]>("/folders"),
  });

  const pageParams = new URLSearchParams();
  if (q.trim()) pageParams.set("q", q.trim());
  for (const tagId of selectedTagIds) pageParams.append("tag_id", String(tagId));
  if (folderFilter === "none") pageParams.set("unfiled", "true");
  else if (folderFilter) pageParams.set("folder_id", folderFilter);
  if (status) pageParams.set("status", status);
  pageParams.set("sort", sortOption.sort);
  pageParams.set("order", sortOption.order);
  const pagesPath = `/pages?${pageParams.toString()}`;

  const pages = useQuery<Page[]>({
    queryKey: [
      "pages",
      q,
      selectedTagIds.join(","),
      folderFilter,
      status,
      sortKey,
    ],
    queryFn: () => api<Page[]>(pagesPath),
    refetchInterval: 8000,
  });
  const me = useQuery<User>({
    queryKey: ["me"],
    queryFn: () => api<User>("/users/me"),
  });

  const createPage = useMutation({
    mutationFn: () =>
      api<Page>("/pages", {
        method: "POST",
        body: JSON.stringify({
          url,
          display_name: displayName.trim() || null,
          selector: selector.trim() || null,
          ignore_patterns: ignorePatterns
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean),
          tag_ids: selectedCreateTagIds,
          folder_id: selectedCreateFolderId
            ? Number(selectedCreateFolderId)
            : null,
          interval_seconds: intervalSeconds,
        }),
      }),
    onSuccess: () => {
      setUrl("");
      setDisplayName("");
      setSelector("");
      setIgnorePatterns("");
      setSelectedCreateTagIds([]);
      setSelectedCreateFolderId("");
      setFormError(null);
      notify("Page added. The first snapshot will be taken shortly.", "success");
      queryClient.invalidateQueries({ queryKey: ["pages"] });
      queryClient.invalidateQueries({ queryKey: ["tags"] });
      queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
    onError: (err) => setFormError(errorMessage(err)),
  });

  const checkNow = useMutation({
    mutationFn: (pageId: number) => api(`/pages/${pageId}/check`, { method: "POST" }),
    onSuccess: () => {
      notify("Check queued.");
      setTimeout(() => queryClient.invalidateQueries({ queryKey: ["pages"] }), 1500);
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const toggleNotify = useMutation({
    mutationFn: ({ pageId, enabled }: { pageId: number; enabled: boolean }) =>
      api<Page>(`/pages/${pageId}`, {
        method: "PATCH",
        body: JSON.stringify({ notify_enabled: enabled }),
      }),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["pages"] });
      notify(
        data.notify_enabled
          ? `Notifications enabled for ${pageLabel(data)}.`
          : `Notifications muted for ${pageLabel(data)}.`,
        "success",
      );
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const deletePage = useMutation({
    mutationFn: (pageId: number) => api(`/pages/${pageId}`, { method: "DELETE" }),
    onSuccess: (_data, pageId) => {
      setSelectedPageIds((previous) => previous.filter((id) => id !== pageId));
      queryClient.invalidateQueries({ queryKey: ["pages"] });
      queryClient.invalidateQueries({ queryKey: ["tags"] });
      queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
  });

  const renamePage = useMutation({
    mutationFn: ({
      pageId,
      name,
    }: {
      pageId: number;
      name: string | null;
    }) =>
      api<Page>(`/pages/${pageId}`, {
        method: "PATCH",
        body: JSON.stringify({ display_name: name }),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["pages"] });
      queryClient.invalidateQueries({ queryKey: ["page"] });
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const bulkAction = useMutation({
    mutationFn: (payload: {
      page_ids: number[];
      action:
        | "pause"
        | "resume"
        | "mute"
        | "unmute"
        | "move_folder"
        | "add_tags"
        | "remove_tags"
        | "delete";
      folder_id?: number | null;
      tag_ids?: number[];
    }) =>
      api<{ updated: number; deleted: number }>("/pages/bulk", {
        method: "POST",
        body: JSON.stringify(payload),
      }),
    onSuccess: (data, variables) => {
      setSelectedPageIds([]);
      notify(
        variables.action === "delete"
          ? `Deleted ${data.deleted} ${data.deleted === 1 ? "page" : "pages"}.`
          : `Updated ${data.updated} ${data.updated === 1 ? "page" : "pages"}.`,
        "success",
      );
      queryClient.invalidateQueries({ queryKey: ["pages"] });
      queryClient.invalidateQueries({ queryKey: ["tags"] });
      queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const saveFolder = useMutation({
    mutationFn: (name: string) =>
      editingFolderId !== null
        ? api<Folder>(`/folders/${editingFolderId}`, {
            method: "PATCH",
            body: JSON.stringify({ name }),
          })
        : api<Folder>("/folders", {
            method: "POST",
            body: JSON.stringify({ name }),
          }),
    onSuccess: () => {
      setFolderName("");
      setEditingFolderId(null);
      setFolderError(null);
      queryClient.invalidateQueries({ queryKey: ["folders"] });
      queryClient.invalidateQueries({ queryKey: ["pages"] });
    },
    onError: (err) => setFolderError(errorMessage(err)),
  });

  const removeFolder = useMutation({
    mutationFn: (folderId: number) => api(`/folders/${folderId}`, { method: "DELETE" }),
    onSuccess: (_data, folderId) => {
      if (editingFolderId === folderId) {
        setEditingFolderId(null);
        setFolderName("");
      }
      if (selectedCreateFolderId === String(folderId)) {
        setSelectedCreateFolderId("");
      }
      updateParams((params) => {
        if (params.get("folder") === String(folderId)) params.delete("folder");
      });
      setFolderError(null);
      queryClient.invalidateQueries({ queryKey: ["folders"] });
      queryClient.invalidateQueries({ queryKey: ["pages"] });
    },
    onError: (err) => setFolderError(errorMessage(err)),
  });

  const saveTag = useMutation({
    mutationFn: (payload: { name: string; color: TagColor }) =>
      editingTagId !== null
        ? api<Tag>(`/tags/${editingTagId}`, {
            method: "PATCH",
            body: JSON.stringify(payload),
          })
        : api<Tag>("/tags", {
            method: "POST",
            body: JSON.stringify(payload),
          }),
    onSuccess: () => {
      setTagName("");
      setTagColor("blue");
      setEditingTagId(null);
      setTagError(null);
      queryClient.invalidateQueries({ queryKey: ["tags"] });
      queryClient.invalidateQueries({ queryKey: ["pages"] });
    },
    onError: (err) => setTagError(errorMessage(err)),
  });

  const removeTag = useMutation({
    mutationFn: (tagId: number) => api(`/tags/${tagId}`, { method: "DELETE" }),
    onSuccess: (_data, tagId) => {
      if (editingTagId === tagId) {
        setEditingTagId(null);
        setTagName("");
        setTagColor("blue");
      }
      setSelectedCreateTagIds((previous) =>
        previous.filter((id) => id !== tagId),
      );
      updateParams((params) => {
        const remaining = params
          .getAll("tag")
          .filter((value) => Number(value) !== tagId);
        params.delete("tag");
        for (const value of remaining) params.append("tag", value);
      });
      setTagError(null);
      queryClient.invalidateQueries({ queryKey: ["tags"] });
      queryClient.invalidateQueries({ queryKey: ["pages"] });
    },
    onError: (err) => setTagError(errorMessage(err)),
  });

  const createLink = useMutation({
    mutationFn: () => api<TelegramLink>("/users/me/telegram/link", { method: "POST" }),
    onSuccess: (data) => setTelegramLink(data),
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const unlink = useMutation({
    mutationFn: () => api("/users/me/telegram/link", { method: "DELETE" }),
    onSuccess: () => {
      setTelegramLink(null);
      queryClient.invalidateQueries({ queryKey: ["me"] });
    },
  });

  function handleCreate(event: FormEvent) {
    event.preventDefault();
    createPage.mutate();
  }

  function handleTagSubmit(event: FormEvent) {
    event.preventDefault();
    const name = tagName.trim();
    if (!name) {
      setTagError("Tag name cannot be empty");
      return;
    }
    saveTag.mutate({ name, color: tagColor });
  }

  function handleFolderSubmit(event: FormEvent) {
    event.preventDefault();
    const name = folderName.trim();
    if (!name) {
      setFolderError("Folder name cannot be empty");
      return;
    }
    saveFolder.mutate(name);
  }

  function togglePageSelection(pageId: number) {
    setSelectedPageIds((previous) =>
      previous.includes(pageId)
        ? previous.filter((id) => id !== pageId)
        : [...previous, pageId],
    );
  }

  function handleBulkTagChange(value: string) {
    if (!value) return;
    const [action, rawTagId] = value.split(":");
    const tagId = Number(rawTagId);
    if (!Number.isInteger(tagId) || tagId <= 0) return;
    bulkAction.mutate({
      page_ids: selectedPageIds,
      action: action === "remove" ? "remove_tags" : "add_tags",
      tag_ids: [tagId],
    });
  }

  const visiblePageIds = pages.data?.map((page) => page.id) ?? [];
  const allVisibleSelected =
    visiblePageIds.length > 0 &&
    visiblePageIds.every((pageId) => selectedPageIds.includes(pageId));
  const someVisibleSelected = visiblePageIds.some((pageId) =>
    selectedPageIds.includes(pageId),
  );

  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate =
        someVisibleSelected && !allVisibleSelected;
    }
  }, [someVisibleSelected, allVisibleSelected]);

  return (
    <div className="stack dashboard">
      <section className="card composer-card">
        <div className="section-head">
          <div>
            <span className="eyebrow">New tracker</span>
            <h1>Track a new page</h1>
            <p className="muted section-subtitle">
              The scraper renders pages in headless Chromium, so JavaScript-heavy
              sites work too.
            </p>
          </div>
        </div>
        <form className="form composer-form" onSubmit={handleCreate}>
          <label className="span-6">
            Page URL
            <input
              type="url"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              required
              placeholder="https://example.com/news"
            />
          </label>
          <label className="span-4">
            Display name (optional)
            <input
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              maxLength={200}
              placeholder="Pricing page"
            />
          </label>
          <label className="span-2">
            Check every
            <select
              value={intervalSeconds}
              onChange={(e) => setIntervalSeconds(Number(e.target.value))}
            >
              <option value={300}>5 minutes</option>
              <option value={900}>15 minutes</option>
              <option value={3600}>1 hour</option>
              <option value={21600}>6 hours</option>
              <option value={86400}>24 hours</option>
            </select>
          </label>
          <label className="span-4">
            CSS selector (optional)
            <input
              value={selector}
              onChange={(e) => setSelector(e.target.value)}
              placeholder="#content or .price"
            />
          </label>
          <label className="span-2">
            Folder (optional)
            <select
              value={selectedCreateFolderId}
              onChange={(e) => setSelectedCreateFolderId(e.target.value)}
            >
              <option value="">No folder</option>
              {folders.data?.map((folder) => (
                <option key={folder.id} value={folder.id}>
                  {folder.name}
                </option>
              ))}
            </select>
          </label>
          <div className="form-field span-4">
            <span className="field-label">Tags (optional)</span>
            <TagPicker
              tags={tags.data ?? []}
              selected={selectedCreateTagIds}
              onChange={setSelectedCreateTagIds}
              emptyText="No tags yet. Use Manage tags to create tags."
            />
          </div>
          <label className="span-6">
            Ignore patterns (optional, one regex per line)
            <textarea
              value={ignorePatterns}
              onChange={(e) => setIgnorePatterns(e.target.value)}
              rows={2}
              placeholder={"^Updated:.*\n\\d{4}-\\d{2}-\\d{2}"}
            />
          </label>
          <button
            className="btn btn-primary composer-submit"
            type="submit"
            disabled={createPage.isPending}
          >
            {createPage.isPending ? "Adding..." : "Add page"}
          </button>
        </form>
        {formError ? <div className="alert error">{formError}</div> : null}
      </section>

      {features.telegram_enabled ? (
        <section className="card telegram-card">
          <div className="row-between">
            <div className="section-head compact">
              <span className="icon-tile" aria-hidden="true">
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.7"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d="m21 4-9 16-3-7-7-3 19-6Z" />
                  <path d="m9 13 6-5" />
                </svg>
              </span>
              <div>
                <h2>Telegram notifications</h2>
                {me.data?.tg_id ? (
                  <p className="muted section-subtitle">
                    Linked to Telegram account {me.data.tg_id}.
                  </p>
                ) : (
                  <p className="muted section-subtitle">
                    Link Telegram to receive change notifications.
                  </p>
                )}
              </div>
            </div>
            <div className="row-actions">
              {me.data?.tg_id ? (
                <button className="btn" onClick={() => unlink.mutate()} disabled={unlink.isPending}>
                  Unlink
                </button>
              ) : (
                <button
                  className="btn"
                  onClick={() => createLink.mutate()}
                  disabled={createLink.isPending}
                >
                  {createLink.isPending ? "Generating..." : "Link Telegram"}
                </button>
              )}
              <button className="btn btn-ghost" onClick={() => me.refetch()}>
                Refresh status
              </button>
            </div>
          </div>
          {telegramLink ? (
            <div className="alert info">
              Open{" "}
              <a href={telegramLink.deep_link} target="_blank" rel="noreferrer">
                {telegramLink.deep_link}
              </a>{" "}
              and press Start in the bot. The link expires at {formatDate(telegramLink.expires_at)}.
            </div>
          ) : null}
        </section>
      ) : null}

      <section className="card filters-card">
        <div className="row-between">
          <div>
            <h2>Find pages</h2>
            <p className="muted section-subtitle">
              Search, filter by tag or status, and sort your trackers.
            </p>
          </div>
          <div className="row-actions">
            <button
              className="btn btn-ghost"
              type="button"
              onClick={() => setShowTagManager((value) => !value)}
              aria-expanded={showTagManager}
            >
              {showTagManager ? "Hide tag manager" : "Manage tags"}
            </button>
            <button
              className="btn btn-ghost"
              type="button"
              onClick={() => setShowFolderManager((value) => !value)}
              aria-expanded={showFolderManager}
            >
              {showFolderManager ? "Hide folder manager" : "Manage folders"}
            </button>
          </div>
        </div>
        <div className="filter-grid">
          <div className="form-field grow">
            <label className="field-label" htmlFor="pages-search">
              Search title or URL
            </label>
            <div className="search-field">
              <SearchIcon className="search-icon" />
              <input
                id="pages-search"
                ref={searchRef}
                type="search"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Escape" && searchInput) {
                    e.preventDefault();
                    setSearchInput("");
                  }
                }}
                placeholder="Search by title or URL"
                aria-keyshortcuts="/"
                title="Press / to search"
              />
              {searchInput ? (
                <button
                  type="button"
                  className="search-clear"
                  aria-label="Clear search"
                  onClick={() => {
                    setSearchInput("");
                    searchRef.current?.focus();
                  }}
                >
                  <CloseIcon />
                </button>
              ) : (
                <kbd className="search-kbd" aria-hidden="true">
                  /
                </kbd>
              )}
            </div>
          </div>
          <label>
            Status
            <select
              value={status}
              onChange={(e) =>
                updateParams((params) => {
                  if (e.target.value) params.set("status", e.target.value);
                  else params.delete("status");
                })
              }
            >
              <option value="">All statuses</option>
              <option value="active">Active</option>
              <option value="paused">Paused</option>
              <option value="error">Error</option>
            </select>
          </label>
          <label>
            Folder
            <select
              value={folderFilter}
              onChange={(e) =>
                updateParams((params) => {
                  if (e.target.value) params.set("folder", e.target.value);
                  else params.delete("folder");
                })
              }
            >
              <option value="">All folders</option>
              <option value="none">Unfiled</option>
              {folders.data?.map((folder) => (
                <option key={folder.id} value={folder.id}>
                  {folder.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Sort
            <select
              value={sortKey}
              onChange={(e) => {
                const next = SORT_OPTIONS.find(
                  (option) => option.value === e.target.value,
                );
                if (!next) return;
                updateParams((params) => {
                  if (next.value === "created:desc") {
                    params.delete("sort");
                    params.delete("order");
                  } else {
                    params.set("sort", next.sort);
                    params.set("order", next.order);
                  }
                });
              }}
            >
              {SORT_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="tag-filter-row" role="group" aria-label="Filter by tag">
          <button
            type="button"
            className={
              selectedTagIds.length === 0
                ? "tag-filter tag-filter-all active"
                : "tag-filter tag-filter-all"
            }
            aria-pressed={selectedTagIds.length === 0}
            onClick={clearTagFilter}
          >
            All tags
          </button>
          {tags.data?.map((tag) => {
            const active = selectedTagIds.includes(tag.id);
            return (
              <button
                key={tag.id}
                type="button"
                className={`tag-filter tag-${tag.color}${active ? " active" : ""}`}
                aria-pressed={active}
                onClick={() => toggleTagFilter(tag.id)}
              >
                {tag.name}
                <span className="tag-count">{tag.page_count}</span>
              </button>
            );
          })}
          {tags.data && tags.data.length === 0 ? (
            <span className="muted small">No tags yet.</span>
          ) : null}
        </div>
        {hasFilters ? (
          <div className="row-actions">
            <button className="btn btn-ghost" type="button" onClick={clearFilters}>
              Clear filters
            </button>
          </div>
        ) : null}

        {showTagManager ? (
          <div className="tag-manager">
            <h3>{editingTagId !== null ? "Edit tag" : "New tag"}</h3>
            <form className="form row-form" onSubmit={handleTagSubmit}>
              <label className="grow">
                Name
                <input
                  value={tagName}
                  onChange={(e) => setTagName(e.target.value)}
                  maxLength={32}
                  required
                  placeholder="News, Pricing, Docs"
                />
              </label>
              <label>
                Color
                <select
                  value={tagColor}
                  onChange={(e) => setTagColor(e.target.value as TagColor)}
                >
                  {TAG_COLORS.map((color) => (
                    <option key={color} value={color}>
                      {colorLabel(color)}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className="btn btn-primary"
                type="submit"
                disabled={saveTag.isPending}
              >
                {saveTag.isPending
                  ? "Saving..."
                  : editingTagId !== null
                    ? "Save tag"
                    : "Add tag"}
              </button>
              {editingTagId !== null ? (
                <button
                  className="btn btn-ghost"
                  type="button"
                  onClick={() => {
                    setEditingTagId(null);
                    setTagName("");
                    setTagColor("blue");
                    setTagError(null);
                  }}
                >
                  Cancel
                </button>
              ) : null}
            </form>
            {tagError ? <div className="alert error">{tagError}</div> : null}
            <div className="tag-manage-list">
              {tags.data?.map((tag) => (
                <div key={tag.id} className="tag-manage-item">
                  <TagChip tag={tag} />
                  <span className="muted small">
                    {tag.page_count} {tag.page_count === 1 ? "page" : "pages"}
                  </span>
                  <button
                    className="btn btn-ghost"
                    type="button"
                    onClick={() => {
                      setEditingTagId(tag.id);
                      setTagName(tag.name);
                      setTagColor(tag.color);
                      setTagError(null);
                    }}
                  >
                    Rename
                  </button>
                  <button
                    className="btn btn-danger"
                    type="button"
                    disabled={removeTag.isPending}
                    onClick={() =>
                      setPendingConfirm({
                        title: "Delete tag",
                        message: `Delete tag "${tag.name}"? Pages will keep their other tags.`,
                        confirmLabel: "Delete tag",
                        danger: true,
                        action: () => removeTag.mutate(tag.id),
                      })
                    }
                  >
                    Delete tag
                  </button>
                </div>
              ))}
              {tags.data && tags.data.length === 0 ? (
                <p className="muted small">
                  No tags yet. Up to 20 tags can be created; each page can have up to 10.
                </p>
              ) : null}
            </div>
          </div>
        ) : null}

        {showFolderManager ? (
          <div className="tag-manager">
            <h3>{editingFolderId !== null ? "Edit folder" : "New folder"}</h3>
            <form className="form row-form" onSubmit={handleFolderSubmit}>
              <label className="grow">
                Name
                <input
                  value={folderName}
                  onChange={(e) => setFolderName(e.target.value)}
                  maxLength={64}
                  required
                  placeholder="Pricing, News, Docs"
                />
              </label>
              <button
                className="btn btn-primary"
                type="submit"
                disabled={saveFolder.isPending}
              >
                {saveFolder.isPending
                  ? "Saving..."
                  : editingFolderId !== null
                    ? "Save folder"
                    : "Add folder"}
              </button>
              {editingFolderId !== null ? (
                <button
                  className="btn btn-ghost"
                  type="button"
                  onClick={() => {
                    setEditingFolderId(null);
                    setFolderName("");
                    setFolderError(null);
                  }}
                >
                  Cancel
                </button>
              ) : null}
            </form>
            {folderError ? <div className="alert error">{folderError}</div> : null}
            <div className="tag-manage-list">
              {folders.data?.map((folder) => (
                <div key={folder.id} className="tag-manage-item">
                  <span className="folder-chip">{folder.name}</span>
                  <span className="muted small">
                    {folder.page_count}{" "}
                    {folder.page_count === 1 ? "page" : "pages"}
                  </span>
                  <button
                    className="btn btn-ghost"
                    type="button"
                    onClick={() => {
                      setEditingFolderId(folder.id);
                      setFolderName(folder.name);
                      setFolderError(null);
                    }}
                  >
                    Rename
                  </button>
                  <button
                    className="btn btn-danger"
                    type="button"
                    disabled={removeFolder.isPending}
                    onClick={() =>
                      setPendingConfirm({
                        title: "Delete folder",
                        message: `Delete folder "${folder.name}"? Its pages will become unfiled.`,
                        confirmLabel: "Delete folder",
                        danger: true,
                        action: () => removeFolder.mutate(folder.id),
                      })
                    }
                  >
                    Delete folder
                  </button>
                </div>
              ))}
              {folders.data && folders.data.length === 0 ? (
                <p className="muted small">
                  No folders yet. Folders are a single level of organization; tags
                  remain available for cross-cutting labels.
                </p>
              ) : null}
            </div>
          </div>
        ) : null}
      </section>

      <section className="stack pages-section">
        <div className="section-head">
          <div>
            <h2>Your pages</h2>
            {pages.data ? (
              <p className="muted section-subtitle">
                {pages.data.length} {pages.data.length === 1 ? "tracker" : "trackers"}
              </p>
            ) : null}
          </div>
          {visiblePageIds.length > 0 ? (
            <label className="select-all">
              <input
                ref={selectAllRef}
                type="checkbox"
                checked={allVisibleSelected}
                aria-label="Select all visible pages"
                onChange={() =>
                  setSelectedPageIds(
                    allVisibleSelected ? [] : visiblePageIds,
                  )
                }
              />
              Select all
            </label>
          ) : null}
        </div>
        {selectedPageIds.length > 0 ? (
          <div className="card bulk-bar" role="region" aria-label="Bulk actions">
            <div className="bulk-summary">
              <strong>{selectedPageIds.length}</strong> selected
              <button
                className="btn btn-ghost btn-sm"
                type="button"
                onClick={() => setSelectedPageIds([])}
              >
                Clear selection
              </button>
            </div>
            <div className="row-actions bulk-actions">
              <button
                className="btn btn-sm"
                type="button"
                disabled={bulkAction.isPending}
                onClick={() =>
                  bulkAction.mutate({
                    page_ids: selectedPageIds,
                    action: "pause",
                  })
                }
              >
                Pause selected
              </button>
              <button
                className="btn btn-sm"
                type="button"
                disabled={bulkAction.isPending}
                onClick={() =>
                  bulkAction.mutate({
                    page_ids: selectedPageIds,
                    action: "resume",
                  })
                }
              >
                Resume selected
              </button>
              <button
                className="btn btn-sm"
                type="button"
                disabled={bulkAction.isPending}
                onClick={() =>
                  bulkAction.mutate({
                    page_ids: selectedPageIds,
                    action: "mute",
                  })
                }
              >
                Mute selected
              </button>
              <button
                className="btn btn-sm"
                type="button"
                disabled={bulkAction.isPending}
                onClick={() =>
                  bulkAction.mutate({
                    page_ids: selectedPageIds,
                    action: "unmute",
                  })
                }
              >
                Unmute selected
              </button>
              <select
                aria-label="Move selected pages to folder"
                value=""
                disabled={bulkAction.isPending}
                onChange={(e) => {
                  if (e.target.value === "") return;
                  bulkAction.mutate({
                    page_ids: selectedPageIds,
                    action: "move_folder",
                    folder_id:
                      e.target.value === "none" ? null : Number(e.target.value),
                  });
                }}
              >
                <option value="">Move to folder...</option>
                <option value="none">No folder</option>
                {folders.data?.map((folder) => (
                  <option key={folder.id} value={folder.id}>
                    {folder.name}
                  </option>
                ))}
              </select>
              <select
                aria-label="Tag selected pages"
                value=""
                disabled={bulkAction.isPending}
                onChange={(e) => handleBulkTagChange(e.target.value)}
              >
                <option value="">Tags...</option>
                {tags.data?.map((tag) => (
                  <option key={`add-${tag.id}`} value={`add:${tag.id}`}>
                    Add tag: {tag.name}
                  </option>
                ))}
                {tags.data?.map((tag) => (
                  <option key={`remove-${tag.id}`} value={`remove:${tag.id}`}>
                    Remove tag: {tag.name}
                  </option>
                ))}
              </select>
              <button
                className="btn btn-sm btn-danger"
                type="button"
                disabled={bulkAction.isPending}
                onClick={() =>
                  setPendingConfirm({
                    title: "Delete pages",
                    message: `Delete ${selectedPageIds.length} selected ${
                      selectedPageIds.length === 1 ? "page" : "pages"
                    } and all their history?`,
                    confirmLabel: "Delete pages",
                    danger: true,
                    action: () =>
                      bulkAction.mutate({
                        page_ids: selectedPageIds,
                        action: "delete",
                      }),
                  })
                }
              >
                Delete selected
              </button>
            </div>
          </div>
        ) : null}
        {pages.isLoading ? (
          <div className="skeleton-stack" role="status" aria-label="Loading pages">
            {[0, 1, 2].map((index) => (
              <div key={index} className="card skeleton-card" aria-hidden="true">
                <span className="skeleton skeleton-title" />
                <span className="skeleton skeleton-line" />
                <span className="skeleton skeleton-meta" />
              </div>
            ))}
          </div>
        ) : null}
        {pages.error ? <div className="alert error">{errorMessage(pages.error)}</div> : null}
        {pages.data && pages.data.length === 0 ? (
          hasFilters ? (
            <div className="card empty-state">
              <span className="empty-icon" aria-hidden="true">
                <SearchIcon />
              </span>
              <p>No pages match your filters.</p>
              <button className="btn" type="button" onClick={clearFilters}>
                Clear filters
              </button>
            </div>
          ) : (
            <div className="card empty-state">
              <span className="empty-icon" aria-hidden="true">
                <PlusIcon />
              </span>
              <p>No pages yet. Add the first one above.</p>
            </div>
          )
        ) : null}
        {pages.data?.map((page) => (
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
                  checked={selectedPageIds.includes(page.id)}
                  onChange={() => togglePageSelection(page.id)}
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
                onClick={() => checkNow.mutate(page.id)}
                disabled={checkNow.isPending || !page.is_active}
                title={page.is_active ? undefined : "Resume the page to run a check"}
              >
                Check now
              </button>
              <button
                className="btn btn-sm"
                onClick={() =>
                  toggleNotify.mutate({
                    pageId: page.id,
                    enabled: !page.notify_enabled,
                  })
                }
                disabled={toggleNotify.isPending}
              >
                {page.notify_enabled ? "Mute" : "Unmute"}
              </button>
              <button
                className="btn btn-sm"
                onClick={() => setRenameTarget(page)}
              >
                Rename
              </button>
              <button
                className="btn btn-sm btn-danger"
                onClick={() =>
                  setPendingConfirm({
                    title: "Delete page",
                    message: "Delete this page and all its history?",
                    confirmLabel: "Delete page",
                    danger: true,
                    action: () => deletePage.mutate(page.id),
                  })
                }
              >
                Delete
              </button>
            </div>
          </article>
        ))}
      </section>
      <ConfirmDialog
        open={pendingConfirm !== null}
        title={pendingConfirm?.title ?? ""}
        message={pendingConfirm?.message ?? ""}
        confirmLabel={pendingConfirm?.confirmLabel ?? "Confirm"}
        danger={pendingConfirm?.danger}
        onConfirm={() => {
          const pending = pendingConfirm;
          setPendingConfirm(null);
          pending?.action();
        }}
        onCancel={() => setPendingConfirm(null)}
      />
      <PromptDialog
        open={renameTarget !== null}
        title="Rename page"
        label="Display name (leave empty to use the scraped title)"
        initialValue={renameTarget?.display_name ?? renameTarget?.title ?? ""}
        placeholder="Pricing page"
        confirmLabel="Save name"
        onSubmit={(value) => {
          if (!renameTarget) return;
          renamePage.mutate({
            pageId: renameTarget.id,
            name: value.trim() || null,
          });
          setRenameTarget(null);
        }}
        onCancel={() => setRenameTarget(null)}
      />
    </div>
  );
}
