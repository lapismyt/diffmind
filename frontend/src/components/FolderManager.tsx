import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useState } from "react";
import { api, errorMessage } from "../api";
import type { Folder } from "../types";
import { ConfirmDialog } from "./Dialog";

interface Props {
  folders: Folder[];
  onDeleted: (folderId: number) => void;
}

export default function FolderManager({ folders, onDeleted }: Props) {
  const queryClient = useQueryClient();
  const [folderName, setFolderName] = useState("");
  const [editingFolderId, setEditingFolderId] = useState<number | null>(null);
  const [folderError, setFolderError] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<Folder | null>(null);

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
      setFolderError(null);
      onDeleted(folderId);
      queryClient.invalidateQueries({ queryKey: ["folders"] });
      queryClient.invalidateQueries({ queryKey: ["pages"] });
    },
    onError: (err) => setFolderError(errorMessage(err)),
  });

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const name = folderName.trim();
    if (!name) {
      setFolderError("Folder name cannot be empty");
      return;
    }
    saveFolder.mutate(name);
  }

  return (
    <div className="tag-manager">
      <h3>{editingFolderId !== null ? "Edit folder" : "New folder"}</h3>
      <form className="form row-form" onSubmit={handleSubmit}>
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
        {folders.map((folder) => (
          <div key={folder.id} className="tag-manage-item">
            <span className="folder-chip">{folder.name}</span>
            <span className="muted small">
              {folder.page_count} {folder.page_count === 1 ? "page" : "pages"}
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
              onClick={() => setPendingDelete(folder)}
            >
              Delete folder
            </button>
          </div>
        ))}
        {folders.length === 0 ? (
          <p className="muted small">
            No folders yet. Folders are a single level of organization; tags
            remain available for cross-cutting labels.
          </p>
        ) : null}
      </div>
      <ConfirmDialog
        open={pendingDelete !== null}
        title="Delete folder"
        message={
          pendingDelete
            ? `Delete folder "${pendingDelete.name}"? Its pages will become unfiled.`
            : ""
        }
        confirmLabel="Delete folder"
        danger
        onCancel={() => setPendingDelete(null)}
        onConfirm={() => {
          if (pendingDelete) removeFolder.mutate(pendingDelete.id);
          setPendingDelete(null);
        }}
      />
    </div>
  );
}
