/** What stands in for rows until they arrive: their height, so nothing jumps. */
export default function Loading({ rows = 3, className = 'px-4' }) {
  return (
    <div role="status" aria-label="Loading" className={`divide-y divide-[var(--color-border)] ${className}`}>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex h-11 items-center justify-between gap-4 sm:h-9">
          <span className="h-2 w-32 rounded bg-[var(--color-border)]" />
          <span className="h-2 w-16 rounded bg-[var(--color-border)]" />
        </div>
      ))}
    </div>
  );
}
