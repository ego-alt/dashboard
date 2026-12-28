import { useEffect, useRef } from 'preact/hooks';

/** Wide enough for the pane to sit beside the page. */
export const PANE_QUERY = '(min-width: 1024px)';

/** A pane at the right: beside the page on desktop (the page moves over; you can keep using it), full screen on phones.
 * Its header has the bar's height: the title, an optional note, then `actions` and ×. Escape or × closes it, and on phones a tap outside too. */
export default function SidePane({ label, title, note, actions, onClose, children }) {
  const ref = useRef(null);
  useEffect(() => {
    document.body.classList.add('logs-pane-open');
    return () => document.body.classList.remove('logs-pane-open');
  }, []);
  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose();
    const onDown = (e) => {
      if (window.matchMedia(PANE_QUERY).matches) return;
      if (ref.current && !ref.current.contains(e.target)) onClose();
    };
    document.addEventListener('keydown', onKey);
    document.addEventListener('pointerdown', onDown);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('pointerdown', onDown);
    };
  }, [onClose]);
  return (
    <aside
      ref={ref}
      aria-label={label}
      className="logs-pane fixed inset-y-0 right-0 z-40 flex w-full flex-col border-l border-[var(--color-border)] bg-[var(--color-bg-elevated)]"
    >
      <header className="flex h-[var(--bar-h)] shrink-0 items-center gap-3 border-b border-[var(--color-border)] px-4">
        {title}
        {note && <span className="hidden text-xs text-[var(--color-text-muted)] sm:inline">{note}</span>}
        <div className="ml-auto flex items-center gap-2">
          {actions}
          <button onClick={onClose} className="btn btn-ghost" aria-label="Close" title="Close (Esc)">×</button>
        </div>
      </header>
      {children}
    </aside>
  );
}
