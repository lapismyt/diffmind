import type { TagRef } from "../types";

interface TagPickerProps {
  tags: TagRef[];
  selected: number[];
  onChange: (tagIds: number[]) => void;
  emptyText?: string;
}

export default function TagPicker({
  tags,
  selected,
  onChange,
  emptyText = "No tags yet. Create tags with Manage tags.",
}: TagPickerProps) {
  if (tags.length === 0) {
    return <span className="muted small">{emptyText}</span>;
  }
  function toggle(tagId: number) {
    if (selected.includes(tagId)) {
      onChange(selected.filter((id) => id !== tagId));
    } else {
      onChange([...selected, tagId]);
    }
  }
  return (
    <div className="tag-picker" role="group" aria-label="Tags">
      {tags.map((tag) => {
        const checked = selected.includes(tag.id);
        return (
          <label
            key={tag.id}
            className={checked ? "tag-option selected" : "tag-option"}
          >
            <input
              type="checkbox"
              checked={checked}
              onChange={() => toggle(tag.id)}
            />
            <span className={`tag-chip tag-${tag.color}`}>{tag.name}</span>
          </label>
        );
      })}
    </div>
  );
}
