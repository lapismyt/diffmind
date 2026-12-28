import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useState } from "react";
import { api, errorMessage } from "../api";
import type { Folder, Page, Tag } from "../types";
import TagPicker from "./TagPicker";
import { useToast } from "./Toast";

interface Props {
  tags: Tag[];
  folders: Folder[];
}

export default function PageCreateForm({ tags, folders }: Props) {
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [url, setUrl] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [selector, setSelector] = useState("");
  const [waitForSelector, setWaitForSelector] = useState("");
  const [waitAfterLoadMs, setWaitAfterLoadMs] = useState(0);
  const [scrollPage, setScrollPage] = useState(false);
  const [ignorePatterns, setIgnorePatterns] = useState("");
  const [alertMode, setAlertMode] = useState("");
  const [alertValue, setAlertValue] = useState("");
  const [intervalSeconds, setIntervalSeconds] = useState(3600);
  const [selectedCreateTagIds, setSelectedCreateTagIds] = useState<number[]>([]);
  const [selectedCreateFolderId, setSelectedCreateFolderId] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const createPage = useMutation({
    mutationFn: () =>
      api<Page>("/pages", {
        method: "POST",
        body: JSON.stringify({
          url,
          display_name: displayName.trim() || null,
          selector: selector.trim() || null,
          wait_for_selector: waitForSelector.trim() || null,
          wait_after_load_ms: waitAfterLoadMs,
          scroll_page: scrollPage,
          ignore_patterns: ignorePatterns
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean),
          alert_condition:
            alertMode && alertValue.trim()
              ? { mode: alertMode, value: alertValue.trim() }
              : null,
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
      setWaitForSelector("");
      setWaitAfterLoadMs(0);
      setScrollPage(false);
      setIgnorePatterns("");
      setAlertMode("");
      setAlertValue("");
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

  function handleCreate(event: FormEvent) {
    event.preventDefault();
    createPage.mutate();
  }

  return (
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
        <label className="span-3">
          Wait for selector (optional)
          <input
            value={waitForSelector}
            onChange={(e) => setWaitForSelector(e.target.value)}
            placeholder=".content-loaded"
          />
        </label>
        <label className="span-1">
          Extra wait (ms)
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
        <label className="checkbox-label span-2">
          <input
            type="checkbox"
            checked={scrollPage}
            onChange={(e) => setScrollPage(e.target.checked)}
          />
          Scroll before capture
        </label>
        <label className="span-2">
          Folder (optional)
          <select
            value={selectedCreateFolderId}
            onChange={(e) => setSelectedCreateFolderId(e.target.value)}
          >
            <option value="">No folder</option>
            {folders.map((folder) => (
              <option key={folder.id} value={folder.id}>
                {folder.name}
              </option>
            ))}
          </select>
        </label>
        <div className="form-field span-4">
          <span className="field-label">Tags (optional)</span>
          <TagPicker
            tags={tags}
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
        <label className="span-2">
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
          <label className="span-4">
            Alert filter value
            <input
              value={alertValue}
              onChange={(e) => setAlertValue(e.target.value)}
              maxLength={256}
              placeholder={alertMode === "regex" ? "price:\\s+\\d+" : "in stock"}
            />
          </label>
        ) : null}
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
  );
}
