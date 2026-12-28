import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, errorMessage } from "../api";
import { pageLabel } from "../pageLabel";
import type { Folder, Page, Tag } from "../types";
import PageCard from "./PageCard";
import { ConfirmDialog, PromptDialog } from "./Dialog";
import { PlusIcon, SearchIcon } from "./Icons";
import { useToast } from "./Toast";

interface Props {
  pages: Page[] | undefined;
  pagesLoading: boolean;
  pagesError: unknown;
  tags: Tag[];
  folders: Folder[];
  hasFilters: boolean;
  onClearFilters: () => void;
}

export default function PagesSection({
  pages,
  pagesLoading,
  pagesError,
  tags,
  folders,
  hasFilters,
  onClearFilters,
}: Props) {
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [selectedPageIds, setSelectedPageIds] = useState<number[]>([]);
  const [pendingConfirm, setPendingConfirm] = useState<{
    title: string;
    message: string;
    confirmLabel: string;
    danger?: boolean;
    action: () => void;
  } | null>(null);
  const [renameTarget, setRenameTarget] = useState<Page | null>(null);
  const selectAllRef = useRef<HTMLInputElement>(null);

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

  const visiblePageIds = pages?.map((page) => page.id) ?? [];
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
    <>
      <section className="stack pages-section">
        <div className="section-head">
          <div>
            <h2>Your pages</h2>
            {pages ? (
              <p className="muted section-subtitle">
                {pages.length} {pages.length === 1 ? "tracker" : "trackers"}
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
                {folders?.map((folder) => (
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
                {tags?.map((tag) => (
                  <option key={`add-${tag.id}`} value={`add:${tag.id}`}>
                    Add tag: {tag.name}
                  </option>
                ))}
                {tags?.map((tag) => (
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
        {pagesLoading ? (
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
        {pagesError ? <div className="alert error">{errorMessage(pagesError)}</div> : null}
        {pages && pages.length === 0 ? (
          hasFilters ? (
            <div className="card empty-state">
              <span className="empty-icon" aria-hidden="true">
                <SearchIcon />
              </span>
              <p>No pages match your filters.</p>
              <button className="btn" type="button" onClick={onClearFilters}>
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
        {pages?.map((page) => (
          <PageCard
            key={page.id}
            page={page}
            selected={selectedPageIds.includes(page.id)}
            checkPending={checkNow.isPending}
            toggleNotifyPending={toggleNotify.isPending}
            onToggleSelect={() => togglePageSelection(page.id)}
            onCheckNow={() => checkNow.mutate(page.id)}
            onToggleNotify={() =>
              toggleNotify.mutate({
                pageId: page.id,
                enabled: !page.notify_enabled,
              })
            }
            onRename={() => setRenameTarget(page)}
            onDelete={() =>
              setPendingConfirm({
                title: "Delete page",
                message: "Delete this page and all its history?",
                confirmLabel: "Delete page",
                danger: true,
                action: () => deletePage.mutate(page.id),
              })
            }
          />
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
    </>
  );
}
