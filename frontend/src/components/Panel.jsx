import { useState } from 'preact/hooks';
import Chevron from './Chevron.jsx';

/**
 * The one card recipe for Monitor, Users and Settings: 16px padding, a title
 * trimmed to its letters (so the space above it matches the space below the
 * content), an optional description and right-hand aside, then the content.
 * `flush` puts the header in a ruled bar and lets the body run edge to edge,
 * for tables. `collapsible` makes the whole header open and close it; `footer`
 * stays under the header when it's closed, and `head({ open, toggle })` draws a header of
 * its own in place of the title row (Monitor's device cards). Services tiles have their own design and don't use this.
 */
export default function Panel({
  title,
  description,
  aside,
  flush = false,
  collapsible = false,
  startOpen = true,
  head = null,
  footer = null,
  as = 'section',
  className = '',
  children,
  ...rest
}) {
  const Tag = as;
  const [open, setOpen] = useState(startOpen);
  const toggle = () => setOpen((o) => !o);
  const shut = collapsible && !open;
  return (
    <Tag className={`bp-card bp-panel ${flush ? 'bp-panel-flush' : ''} ${shut ? 'bp-panel-shut' : ''} ${className}`} {...rest}>
      {head ? <div className="bp-panel-head relative">{head({ open, toggle })}</div> : (title || aside) && (
        <div className={`bp-panel-head ${collapsible ? 'relative' : ''}`}>
          <div className="bp-panel-row">
            {title && (
              <h3 className="bp-panel-title">
                {collapsible ? (
                  <button type="button" onClick={toggle} aria-expanded={open} className="cursor-pointer text-left after:absolute after:inset-0">
                    {title}
                  </button>
                ) : title}
              </h3>
            )}
            {(aside || collapsible) && (
              <div className="bp-panel-aside">
                {aside}
                {collapsible && <Chevron open={open} />}
              </div>
            )}
          </div>
          {/* Full width under the title row, even when there's an aside. */}
          {description && <p className="bp-panel-desc">{description}</p>}
        </div>
      )}
      {!shut && children}
      {footer && <div className="bp-panel-foot">{footer}</div>}
    </Tag>
  );
}
