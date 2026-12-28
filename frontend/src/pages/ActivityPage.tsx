import { useInfiniteQuery, useMutation } from "@tanstack/react-query";
import { FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { api, errorMessage } from "../api";
import { SparklesIcon } from "../components/Icons";
import { useToast } from "../components/Toast";
import { formatDate, formatRelative } from "../format";
import type { AskResponse, ChangePage } from "../types";
import { useFeatures } from "../useFeatures";

export default function ActivityPage() {
  const features = useFeatures();
  const { notify } = useToast();
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<string | null>(null);

  const feed = useInfiniteQuery({
    queryKey: ["activity-feed"],
    queryFn: ({ pageParam }) => {
      const params = new URLSearchParams({ limit: "30" });
      if (pageParam) params.set("before", pageParam);
      return api<ChangePage>(`/changes?${params.toString()}`);
    },
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
    refetchInterval: 15000,
  });

  const items = (feed.data?.pages ?? []).flatMap((page) => page.items);

  const ask = useMutation({
    mutationFn: (text: string) =>
      api<AskResponse>("/ask", {
        method: "POST",
        body: JSON.stringify({ question: text }),
      }),
    onSuccess: (data) => setAnswer(data.answer),
    onError: (err) => notify(errorMessage(err), "error"),
  });

  function handleAsk(event: FormEvent) {
    event.preventDefault();
    const trimmed = question.trim();
    if (!trimmed) return;
    setAnswer(null);
    ask.mutate(trimmed);
  }

  return (
    <div className="stack dashboard">
      <section className="card">
        <span className="eyebrow">Activity</span>
        <h1>All pages feed</h1>
        <p className="muted section-subtitle">
          The latest changes across every tracked page, newest first.
        </p>
        {feed.isLoading ? (
          <div className="loading-card">
            <span className="spinner" aria-hidden="true" />
            <span className="muted">Loading activity...</span>
          </div>
        ) : null}
        {feed.isError ? (
          <div className="alert error" role="alert">
            {errorMessage(feed.error)}
          </div>
        ) : null}
        {feed.isSuccess && items.length === 0 ? (
          <p className="muted">
            No changes yet. Changes appear here as soon as your pages update.
          </p>
        ) : null}
        <div className="history-list" aria-label="Recent changes">
          {items.map((item) => (
            <Link
              key={item.id}
              to={`/pages/${item.page_id}`}
              className="history-item activity-item"
            >
              <div className="row-between">
                <strong>
                  {item.page_title || item.page_url || `Page #${item.page_id}`}
                </strong>
                <time
                  className="muted small"
                  dateTime={item.created_at}
                  title={formatDate(item.created_at)}
                >
                  {formatRelative(item.created_at)}
                </time>
              </div>
              {item.page_url ? (
                <div className="small muted break-all">{item.page_url}</div>
              ) : null}
              <div className="small muted clamp-2">
                {item.summary || `Diff (${item.diff_length} chars)`}
              </div>
            </Link>
          ))}
        </div>
        {feed.hasNextPage ? (
          <div className="row-actions history-more">
            <button
              className="btn"
              type="button"
              onClick={() => feed.fetchNextPage()}
              disabled={feed.isFetchingNextPage}
            >
              {feed.isFetchingNextPage ? "Loading older..." : "Load older changes"}
            </button>
          </div>
        ) : null}
      </section>

      {features.ai_enabled ? (
        <section className="card" id="global-ask">
          <div className="section-head compact">
            <span className="icon-tile" aria-hidden="true">
              <SparklesIcon />
            </span>
            <div>
              <h2>Ask across all pages</h2>
              <p className="muted section-subtitle">
                Ask a question about recent changes across every tracked page.
              </p>
            </div>
          </div>
          <form className="form" onSubmit={handleAsk}>
            <label>
              Your question
              <textarea
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                rows={3}
                maxLength={2000}
                required
                placeholder="What changed in the last day across all my pages?"
              />
            </label>
            <div className="row-actions">
              <button
                className="btn btn-primary"
                type="submit"
                disabled={ask.isPending || !question.trim()}
              >
                {ask.isPending ? "Thinking..." : "Ask AI"}
              </button>
            </div>
          </form>
          {answer ? (
            <div className="alert info" role="status">
              {answer}
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
