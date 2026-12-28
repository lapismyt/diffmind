import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useState } from "react";
import { api, errorMessage } from "../api";
import type { Tag, TagColor } from "../types";
import { TAG_COLORS } from "../types";
import { ConfirmDialog } from "./Dialog";
import TagChip from "./TagChip";

interface Props {
  tags: Tag[];
  onDeleted: (tagId: number) => void;
}

function colorLabel(color: TagColor): string {
  return color.charAt(0).toUpperCase() + color.slice(1);
}

export default function TagManager({ tags, onDeleted }: Props) {
  const queryClient = useQueryClient();
  const [tagName, setTagName] = useState("");
  const [tagColor, setTagColor] = useState<TagColor>("blue");
  const [editingTagId, setEditingTagId] = useState<number | null>(null);
  const [tagError, setTagError] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<Tag | null>(null);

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
      setTagError(null);
      onDeleted(tagId);
      queryClient.invalidateQueries({ queryKey: ["tags"] });
      queryClient.invalidateQueries({ queryKey: ["pages"] });
    },
    onError: (err) => setTagError(errorMessage(err)),
  });

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const name = tagName.trim();
    if (!name) {
      setTagError("Tag name cannot be empty");
      return;
    }
    saveTag.mutate({ name, color: tagColor });
  }

  return (
    <div className="tag-manager">
      <h3>{editingTagId !== null ? "Edit tag" : "New tag"}</h3>
      <form className="form row-form" onSubmit={handleSubmit}>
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
        {tags.map((tag) => (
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
              onClick={() => setPendingDelete(tag)}
            >
              Delete tag
            </button>
          </div>
        ))}
        {tags.length === 0 ? (
          <p className="muted small">
            No tags yet. Up to 20 tags can be created; each page can have up to
            10.
          </p>
        ) : null}
      </div>
      <ConfirmDialog
        open={pendingDelete !== null}
        title="Delete tag"
        message={
          pendingDelete
            ? `Delete tag "${pendingDelete.name}"? Pages will keep their other tags.`
            : ""
        }
        confirmLabel="Delete tag"
        danger
        onCancel={() => setPendingDelete(null)}
        onConfirm={() => {
          if (pendingDelete) removeTag.mutate(pendingDelete.id);
          setPendingDelete(null);
        }}
      />
    </div>
  );
}
