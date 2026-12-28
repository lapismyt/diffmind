import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api";
import BookmarkImport from "../components/BookmarkImport";
import { CloseIcon, InboxIcon, SearchIcon } from "../components/Icons";
import FolderManager from "../components/FolderManager";
import PageCreateForm from "../components/PageCreateForm";
import PagesSection from "../components/PagesSection";
import TagManager from "../components/TagManager";
import TelegramCard from "../components/TelegramCard";
import { formatDate, formatInterval, formatRelative } from "../format";
import type { Folder, Page, Tag } from "../types";
import { useFeatures } from "../useFeatures";

export { formatDate, formatInterval, formatRelative };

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

export default function DashboardPage() {
  const features = useFeatures();
  const [searchParams, setSearchParams] = useSearchParams();
  const [showTagManager, setShowTagManager] = useState(false);
  const [showFolderManager, setShowFolderManager] = useState(false);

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

  return (
    <div className="stack dashboard">
      <PageCreateForm tags={tags.data ?? []} folders={folders.data ?? []} />

      <BookmarkImport folderId={null} />

      {features.telegram_enabled ? <TelegramCard /> : null}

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
          <TagManager
            tags={tags.data ?? []}
            onDeleted={(tagId) =>
              updateParams((params) => {
                const remaining = params
                  .getAll("tag")
                  .filter((value) => Number(value) !== tagId);
                params.delete("tag");
                for (const value of remaining) params.append("tag", value);
              })
            }
          />
        ) : null}

        {showFolderManager ? (
          <FolderManager
            folders={folders.data ?? []}
            onDeleted={(folderId) =>
              updateParams((params) => {
                if (params.get("folder") === String(folderId)) {
                  params.delete("folder");
                }
              })
            }
          />
        ) : null}
      </section>

      <PagesSection
        pages={pages.data}
        pagesLoading={pages.isLoading}
        pagesError={pages.error}
        tags={tags.data ?? []}
        folders={folders.data ?? []}
        hasFilters={hasFilters}
        onClearFilters={clearFilters}
      />
    </div>
  );
}
