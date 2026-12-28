import { useMutation } from "@tanstack/react-query";
import { FormEvent, useState } from "react";
import { api, errorMessage } from "../api";
import type { AskResponse } from "../types";
import { SparklesIcon } from "./Icons";
import { useToast } from "./Toast";

const ASK_SUGGESTIONS = [
  "What changed in the last few updates?",
  "Summarize the most important changes.",
  "What is the most recent change?",
];

interface Props {
  pageId: number;
  semanticSearchEnabled: boolean;
}

export default function PageAskCard({ pageId, semanticSearchEnabled }: Props) {
  const { notify } = useToast();
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<string | null>(null);

  const ask = useMutation({
    mutationFn: (q: string) =>
      api<AskResponse>(`/pages/${pageId}/ask`, {
        method: "POST",
        body: JSON.stringify({ question: q }),
      }),
    onSuccess: (data) => setAnswer(data.answer),
    onError: (err) => notify(errorMessage(err), "error"),
  });

  function handleAsk(event: FormEvent) {
    event.preventDefault();
    if (!question.trim()) return;
    setAnswer(null);
    ask.mutate(question.trim());
  }

  return (
    <section className="card ask-card">
      <h2>Ask AI about this page</h2>
      <p className="muted section-subtitle">
        {semanticSearchEnabled
          ? "The assistant finds the most relevant moments in this page's history."
          : "The assistant answers using the recorded change history of this page."}
      </p>
      <div className="prompt-suggestions" aria-label="Suggested questions">
        {ASK_SUGGESTIONS.map((suggestion) => (
          <button
            key={suggestion}
            type="button"
            className="suggestion-chip"
            onClick={() => setQuestion(suggestion)}
          >
            <SparklesIcon />
            {suggestion}
          </button>
        ))}
      </div>
      <form className="form" onSubmit={handleAsk}>
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          rows={3}
          placeholder="What changed in the last few updates?"
        />
        <button className="btn btn-primary" type="submit" disabled={ask.isPending}>
          {ask.isPending ? "Thinking..." : "Ask"}
        </button>
      </form>
      {answer ? <div className="answer-box">{answer}</div> : null}
    </section>
  );
}
