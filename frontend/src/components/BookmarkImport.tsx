import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useState } from "react";
import { api, errorMessage } from "../api";
import type { PageImportResponse } from "../types";
import { useToast } from "./Toast";

export default function BookmarkImport({
  folderId,
}: {
  folderId: number | null;
}) {
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [open, setOpen] = useState(false);
  const [urls, setUrls] = useState("");
  const [html, setHtml] = useState("");
  const [result, setResult] = useState<PageImportResponse | null>(null);

  const importPages = useMutation({
    mutationFn: () =>
      api<PageImportResponse>("/pages/import", {
        method: "POST",
        body: JSON.stringify({
          urls: urls
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean),
          bookmarks_html: html.trim() || null,
          folder_id: folderId,
        }),
      }),
    onSuccess: (data) => {
      setResult(data);
      setUrls("");
      setHtml("");
      queryClient.invalidateQueries({ queryKey: ["pages"] });
      queryClient.invalidateQueries({ queryKey: ["folders"] });
      queryClient.invalidateQueries({ queryKey: ["tags"] });
      notify(
        `Imported ${data.created.length} ${data.created.length === 1 ? "page" : "pages"}.`,
        "success",
      );
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!urls.trim() && !html.trim()) return;
    importPages.mutate();
  }

  return (
    <section className="card">
      <div className="row-between">
        <div>
          <h2>Import bookmarks</h2>
          <p className="muted section-subtitle">
            Paste one URL per line or an exported bookmarks HTML file.
          </p>
        </div>
        <button
          className="btn btn-ghost"
          type="button"
          onClick={() => setOpen((value) => !value)}
          aria-expanded={open}
        >
          {open ? "Hide import" : "Import bookmarks"}
        </button>
      </div>
      {open ? (
        <form className="form" onSubmit={handleSubmit}>
          <label>
            URLs (one per line)
            <textarea
              value={urls}
              onChange={(e) => setUrls(e.target.value)}
              rows={3}
              placeholder={"https://example.com/news\nhttps://example.com/pricing"}
            />
          </label>
          <label>
            Bookmarks HTML (optional)
            <textarea
              value={html}
              onChange={(e) => setHtml(e.target.value)}
              rows={3}
              placeholder="Paste the contents of a bookmarks.html export"
            />
          </label>
          <div className="row-actions">
            <button
              className="btn btn-primary"
              type="submit"
              disabled={importPages.isPending || (!urls.trim() && !html.trim())}
            >
              {importPages.isPending ? "Importing..." : "Import pages"}
            </button>
          </div>
        </form>
      ) : null}
      {result ? (
        <div className="alert info">
          <div>
            Imported {result.created.length} pages, skipped {result.skipped.length}.
          </div>
          {result.skipped.length > 0 ? (
            <ul className="small">
              {result.skipped.slice(0, 10).map((item, index) => (
                <li key={`${item.url}-${index}`}>
                  {item.url || "(empty)"} — {item.reason}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
