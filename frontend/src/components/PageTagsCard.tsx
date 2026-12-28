import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import type { Page, Tag } from "../types";
import TagPicker from "./TagPicker";
import { useToast } from "./Toast";

interface Props {
  pageId: number;
  page: Page;
  tags: Tag[];
  tagsLoading: boolean;
}

export default function PageTagsCard({
  pageId,
  page,
  tags,
  tagsLoading,
}: Props) {
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [selectedTagIds, setSelectedTagIds] = useState<number[]>([]);

  useEffect(() => {
    setSelectedTagIds((page.tags ?? []).map((tag) => tag.id));
    // Only initialize inputs when loading a different page, not on background polling.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page.id]);

  const saveTags = useMutation({
    mutationFn: () =>
      api<Page>(`/pages/${pageId}`, {
        method: "PATCH",
        body: JSON.stringify({ tag_ids: selectedTagIds }),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["page", pageId], data);
      notify("Tags updated.", "success");
      queryClient.invalidateQueries({ queryKey: ["pages"] });
      queryClient.invalidateQueries({ queryKey: ["tags"] });
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const savedTagIds = [...(page.tags ?? []).map((tag) => tag.id)]
    .sort()
    .join(",");
  const editedTagIds = [...selectedTagIds].sort().join(",");
  const tagsDirty = savedTagIds !== editedTagIds;

  return (
    <section className="card">
      <h2>Tags</h2>
      <p className="muted section-subtitle">
        Group this page with tags. Tags are created and renamed from the
        dashboard.
      </p>
      <TagPicker
        tags={tags}
        selected={selectedTagIds}
        onChange={setSelectedTagIds}
        emptyText="No tags yet. Create tags from the dashboard."
      />
      <div className="row-actions">
        <button
          className="btn btn-primary"
          type="button"
          onClick={() => saveTags.mutate()}
          disabled={saveTags.isPending || tagsLoading || !tagsDirty}
          title={!tagsDirty ? "No unsaved changes" : undefined}
        >
          {saveTags.isPending ? "Saving..." : "Save tags"}
        </button>
      </div>
    </section>
  );
}
