import { useMutation } from "@tanstack/react-query";
import { api, errorMessage } from "../api";
import type { PagePreviewResponse } from "../types";
import { useToast } from "./Toast";

export default function SelectorPreview({
  url,
  selector,
  waitForSelector,
  waitAfterLoadMs,
  scrollPage,
  ignorePatterns,
}: {
  url: string;
  selector: string;
  waitForSelector: string;
  waitAfterLoadMs: number;
  scrollPage: boolean;
  ignorePatterns: string[];
}) {
  const { notify } = useToast();
  const preview = useMutation({
    mutationFn: () =>
      api<PagePreviewResponse>("/pages/preview", {
        method: "POST",
        body: JSON.stringify({
          url,
          selector: selector.trim() || null,
          wait_for_selector: waitForSelector.trim() || null,
          wait_after_load_ms: waitAfterLoadMs,
          scroll_page: scrollPage,
          ignore_patterns: ignorePatterns,
        }),
      }),
    onError: (err) => notify(errorMessage(err), "error"),
  });

  return (
    <div className="stack">
      <div className="row-actions">
        <button
          className="btn"
          type="button"
          onClick={() => preview.mutate()}
          disabled={preview.isPending || !url}
        >
          {preview.isPending ? "Rendering preview..." : "Preview extraction"}
        </button>
        <span className="muted small">
          Fetches the page now with these settings without saving a snapshot.
        </span>
      </div>
      {preview.data ? (
        <div className="alert info">
          <div className="small muted">
            {preview.data.title || "Untitled"} · {preview.data.final_url} ·{" "}
            {preview.data.content_length} chars
            {preview.data.truncated ? " (preview truncated)" : ""}
          </div>
          <pre className="diff small">{preview.data.content}</pre>
        </div>
      ) : null}
    </div>
  );
}
