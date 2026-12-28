import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import type { Folder, Page } from "../types";
import { useToast } from "./Toast";

interface Props {
  pageId: number;
  page: Page;
  folders: Folder[];
}

export default function PageDetailsCard({ pageId, page, folders }: Props) {
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [displayNameInput, setDisplayNameInput] = useState("");
  const [folderIdInput, setFolderIdInput] = useState("");

  useEffect(() => {
    setDisplayNameInput(page.display_name ?? "");
    setFolderIdInput(page.folder ? String(page.folder.id) : "");
    // Only initialize inputs when loading a different page, not on background polling.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page.id]);

  const saveDetails = useMutation({
    mutationFn: () =>
      api<Page>(`/pages/${pageId}`, {
        method: "PATCH",
        body: JSON.stringify({
          display_name: displayNameInput.trim() || null,
          folder_id: folderIdInput ? Number(folderIdInput) : null,
        }),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["page", pageId], data);
      notify("Page details updated.", "success");
      queryClient.invalidateQueries({ queryKey: ["pages"] });
      queryClient.invalidateQueries({ queryKey: ["folders"] });
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const detailsDirty =
    displayNameInput.trim() !== (page.display_name ?? "") ||
    folderIdInput !== (page.folder ? String(page.folder.id) : "");

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    saveDetails.mutate();
  }

  return (
    <section className="card">
      <h2>Page details</h2>
      <p className="muted section-subtitle">
        Rename the page for notifications, summaries and Q&amp;A, and put it in
        one optional folder.
      </p>
      <form className="form" onSubmit={handleSubmit}>
        <label>
          Display name
          <input
            value={displayNameInput}
            onChange={(e) => setDisplayNameInput(e.target.value)}
            maxLength={200}
            placeholder={page.title || "Pricing page"}
          />
        </label>
        <label>
          Folder
          <select
            value={folderIdInput}
            onChange={(e) => setFolderIdInput(e.target.value)}
          >
            <option value="">No folder</option>
            {folders.map((folder) => (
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
  );
}
