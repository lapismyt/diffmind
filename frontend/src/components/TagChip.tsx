import type { TagRef } from "../types";

export default function TagChip({ tag }: { tag: TagRef }) {
  return <span className={`tag-chip tag-${tag.color}`}>{tag.name}</span>;
}
