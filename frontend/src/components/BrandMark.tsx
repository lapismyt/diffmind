export default function BrandMark({ size = "md" }: { size?: "md" | "lg" }) {
  return (
    <span className={`brand-mark brand-mark-${size}`} aria-hidden="true">
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M12 2.75 20 7.25v9.5L12 21.25 4 16.75v-9.5L12 2.75Z" />
        <path d="m4 7.25 8 4.5 8-4.5M12 11.75v9.5" />
      </svg>
    </span>
  );
}
