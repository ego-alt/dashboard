/** A card's figures, ruled off from each other like a drawing's title block. */
export default function Readings({ items }) {
  return (
    <dl className="grid grid-cols-4 divide-x divide-[var(--color-border)] border-b border-[var(--color-border)]">
      {items.map(([label, value]) => (
        <div key={label} className="min-w-0 py-3 pl-3 pr-1 first:pl-4">
          <dt className="text-xs text-[var(--color-text-muted)]">{label}</dt>
          <dd className="mt-1 truncate font-mono text-sm text-[var(--color-text-primary)]">{value}</dd>
        </div>
      ))}
    </dl>
  );
}
