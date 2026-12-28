import { useState } from "react";
import { CheckIcon, CopyIcon } from "./Icons";

export default function DiffView({ diff }: { diff: string }) {
  const [copied, setCopied] = useState(false);

  if (!diff) {
    return <div className="muted">Empty diff</div>;
  }
  const lines = diff.split("\n");
  let added = 0;
  let removed = 0;
  for (const line of lines) {
    if (line.startsWith("+") && !line.startsWith("+++")) added++;
    else if (line.startsWith("-") && !line.startsWith("---")) removed++;
  }

  async function copyDiff() {
    try {
      await navigator.clipboard.writeText(diff);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard access can be denied; the text remains selectable.
    }
  }

  return (
    <div className="diff-view">
      <div className="diff-toolbar">
        <div className="diff-stats" aria-label="Diff statistics">
          <span className="diff-stat diff-stat-add">+{added} added</span>
          <span className="diff-stat diff-stat-del">−{removed} removed</span>
        </div>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={copyDiff}
        >
          {copied ? <CheckIcon /> : <CopyIcon />}
          {copied ? "Copied" : "Copy diff"}
        </button>
      </div>
      <pre className="diff">
        {lines.map((line, index) => {
          let cls = "diff-line";
          if (line.startsWith("+") && !line.startsWith("+++")) cls += " diff-add";
          else if (line.startsWith("-") && !line.startsWith("---")) cls += " diff-del";
          else if (line.startsWith("@@")) cls += " diff-hunk";
          else if (
            line.startsWith("---") ||
            line.startsWith("+++") ||
            line.startsWith("diff ")
          )
            cls += " diff-meta";
          return (
            <span key={index} className={cls}>
              {line || " "}
              {"\n"}
            </span>
          );
        })}
      </pre>
    </div>
  );
}
