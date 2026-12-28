/** The chevron a folding header shows: down when shut, up when open. */
export default function Chevron({ open, className = '' }) {
  return (
    <svg viewBox="0 0 12 12" className={`h-3 w-3 shrink-0 text-[var(--color-text-muted)] ${open ? 'rotate-180' : ''} ${className}`} aria-hidden>
      <path d="M2 4l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.5" />
    </svg>
  );
}
