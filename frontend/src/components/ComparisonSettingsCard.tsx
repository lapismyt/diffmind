import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import type { Page } from "../types";
import SelectorPreview from "./SelectorPreview";
import { useToast } from "./Toast";

interface Props {
  pageId: number;
  page: Page;
}

export default function ComparisonSettingsCard({ pageId, page }: Props) {
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [selectorInput, setSelectorInput] = useState("");
  const [waitForSelectorInput, setWaitForSelectorInput] = useState("");
  const [waitAfterLoadMs, setWaitAfterLoadMs] = useState(0);
  const [scrollPage, setScrollPage] = useState(false);
  const [ignoreInput, setIgnoreInput] = useState("");
  const [alertMode, setAlertMode] = useState("");
  const [alertValue, setAlertValue] = useState("");

  useEffect(() => {
    setSelectorInput(page.selector ?? "");
    setWaitForSelectorInput(page.wait_for_selector ?? "");
    setWaitAfterLoadMs(page.wait_after_load_ms ?? 0);
    setScrollPage(Boolean(page.scroll_page));
    setIgnoreInput((page.ignore_patterns ?? []).join("\n"));
    setAlertMode(page.alert_condition?.mode ?? "");
    setAlertValue(page.alert_condition?.value ?? "");
    // Only initialize inputs when loading a different page, not on background polling.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page.id]);

  const saveComparison = useMutation({
    mutationFn: () =>
      api<Page>(`/pages/${pageId}`, {
        method: "PATCH",
        body: JSON.stringify({
          selector: selectorInput.trim() || null,
          wait_for_selector: waitForSelectorInput.trim() || null,
          wait_after_load_ms: waitAfterLoadMs,
          scroll_page: scrollPage,
          ignore_patterns: ignoreInput
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean),
          alert_condition:
            alertMode && alertValue.trim()
              ? { mode: alertMode, value: alertValue.trim() }
              : null,
        }),
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(["page", pageId], data);
      notify("Selector and ignore patterns updated.", "success");
      queryClient.invalidateQueries({ queryKey: ["pages"] });
    },
    onError: (err) => notify(errorMessage(err), "error"),
  });

  const normalizedIgnore = ignoreInput
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .join("\n");
  const comparisonDirty =
    selectorInput.trim() !== (page.selector ?? "") ||
    waitForSelectorInput.trim() !== (page.wait_for_selector ?? "") ||
    waitAfterLoadMs !== (page.wait_after_load_ms ?? 0) ||
    scrollPage !== Boolean(page.scroll_page) ||
    normalizedIgnore !== (page.ignore_patterns ?? []).join("\n") ||
    alertMode !== (page.alert_condition?.mode ?? "") ||
    alertValue.trim() !== (page.alert_condition?.value ?? "");

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    saveComparison.mutate();
  }

  return (
    <section className="card">
      <h2>Comparison settings</h2>
      <p className="muted section-subtitle">
        Limit the watched area with a CSS selector and drop noisy lines with
        regular expressions (one pattern per line).
      </p>
      <form className="form" onSubmit={handleSubmit}>
        <label>
          CSS selector
          <input
            value={selectorInput}
            onChange={(e) => setSelectorInput(e.target.value)}
            placeholder="#content or .price"
          />
        </label>
        <label>
          Wait for CSS selector (optional)
          <input
            value={waitForSelectorInput}
            onChange={(e) => setWaitForSelectorInput(e.target.value)}
            placeholder=".content-loaded or #app"
          />
        </label>
        <label>
          Extra wait after load (ms)
          <input
            type="number"
            min={0}
            max={15000}
            step={250}
            value={waitAfterLoadMs}
            onChange={(e) =>
              setWaitAfterLoadMs(
                Math.min(15000, Math.max(0, Number(e.target.value) || 0)),
              )
            }
          />
        </label>
        <label className="checkbox-label">
          <input
            type="checkbox"
            checked={scrollPage}
            onChange={(e) => setScrollPage(e.target.checked)}
          />
          Scroll the page before capturing (for lazy-loaded content)
        </label>
        <label>
          Ignore patterns
          <textarea
            value={ignoreInput}
            onChange={(e) => setIgnoreInput(e.target.value)}
            rows={3}
            placeholder={"^Updated:.*\n\\d{4}-\\d{2}-\\d{2}"}
          />
        </label>
        <div className="row-form">
          <label>
            Alert filter
            <select
              value={alertMode}
              onChange={(e) => setAlertMode(e.target.value)}
            >
              <option value="">Any change</option>
              <option value="contains">Diff contains</option>
              <option value="not_contains">Diff does not contain</option>
              <option value="regex">Diff matches regex</option>
            </select>
          </label>
          {alertMode ? (
            <label className="grow">
              Alert filter value
              <input
                value={alertValue}
                onChange={(e) => setAlertValue(e.target.value)}
                maxLength={256}
                placeholder={alertMode === "regex" ? "price:\\s+\\d+" : "in stock"}
              />
            </label>
          ) : null}
        </div>
        <SelectorPreview
          url={page.url}
          selector={selectorInput}
          waitForSelector={waitForSelectorInput}
          waitAfterLoadMs={waitAfterLoadMs}
          scrollPage={scrollPage}
          ignorePatterns={normalizedIgnore ? normalizedIgnore.split("\n") : []}
        />
        <div className="row-actions">
          <button
            className="btn btn-primary"
            type="submit"
            disabled={saveComparison.isPending || !comparisonDirty}
            title={!comparisonDirty ? "No unsaved changes" : undefined}
          >
            {saveComparison.isPending
              ? "Saving..."
              : "Save comparison settings"}
          </button>
        </div>
      </form>
    </section>
  );
}
