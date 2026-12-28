/** A card's list of things to act on (where you're signed in, API tokens, accounts), ruled apart. */
export function ItemList({ className = '', children }) {
  return <ul className={`divide-y divide-[var(--color-border)] ${className}`}>{children}</ul>;
}

/** One of them: its name and a small tag, a muted line of details, its actions at the right
 * (under it when there's no room), and whatever it has open below. */
export function Item({ name, tag, detail, actions, children }) {
  return (
    <li className="py-2 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <div className="min-w-0">
          <div className="font-medium text-[var(--color-text-primary)]">
            {name}
            {tag && <span className="ml-2 text-xs font-normal">{tag}</span>}
          </div>
          {detail && <div className="text-xs text-[var(--color-text-muted)]">{detail}</div>}
        </div>
        {actions && <div className="flex items-center gap-3">{actions}</div>}
      </div>
      {children && <div className="mt-2">{children}</div>}
    </li>
  );
}
