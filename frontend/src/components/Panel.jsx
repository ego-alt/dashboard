import { useState } from 'preact/hooks';

/**
 * The one card recipe for Monitor, Users and Settings: 16px padding, a title
 * trimmed to its letters (so the space above it matches the space below the
 * content), an optional description and right-hand aside, then the content.
 * `flush` puts the header in a ruled bar and lets the body run edge to edge,
 * for tables. `collapsible` makes the whole header open and close it, with the
 * device cards' chevron. Services tiles have their own design and don't use this.
 */
export default function Panel({
  title,
  description,
  aside,
  flush = false,
  collapsible = false,
  as = 'section',
  className = '',
  children,
  ...rest
}) {
  const Tag = as;
  const [open, setOpen] = useState(true);
  const shut = collapsible && !open;
  return (
    <Tag className={`bp-card bp-panel ${flush ? 'bp-panel-flush' : ''} ${shut ? 'bp-panel-shut' : ''} ${className}`} {...rest}>
      {(title || aside) && (
        <div className={`bp-panel-head ${collapsible ? 'relative' : ''}`}>
          <div className="bp-panel-row">
            {title && (collapsible
              ? (
                <h3 className="bp-panel-title">
                  <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className="cursor-pointer text-left after:absolute after:inset-0">
                    {title}
                  </button>
                </h3>
              )
              : <h3 className="bp-panel-title">{title}</h3>)}
            {(aside || collapsible) && (
              <div className="bp-panel-aside">
                {aside}
                {collapsible && (
                  <svg viewBox="0 0 12 12" className={`h-3 w-3 shrink-0 text-[var(--color-text-muted)] ${open ? 'rotate-180' : ''}`} aria-hidden>
                    <path d="M2 4l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.5" />
                  </svg>
                )}
              </div>
            )}
          </div>
          {/* Full width under the title row, even when there's an aside. */}
          {description && <p className="bp-panel-desc">{description}</p>}
        </div>
      )}
      {!shut && children}
    </Tag>
  );
}
