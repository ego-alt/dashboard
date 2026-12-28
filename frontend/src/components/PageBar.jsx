import { NavLink } from '../lib/router.jsx';

export const MONITOR = [
  { to: '/admin/monitor', label: 'Devices' },
  { to: '/admin/monitor/models', label: 'Models' },
  { to: '/admin/monitor/backups', label: 'Backups' },
];

const hms = (t) => [t.getHours(), t.getMinutes(), t.getSeconds()].map((n) => String(n).padStart(2, '0')).join(':');

/** When the page's data last came in: a square mark and the time. A click pauses or resumes the page. */
function Freshness({ fresh }) {
  const { live, stale, at, toggle } = fresh;
  const tone = stale ? 'var(--color-danger)' : live ? 'var(--color-ok)' : 'var(--color-text-muted)';
  const word = stale ? 'stale' : live ? '' : 'paused';
  return (
    <button
      type="button"
      onClick={toggle}
      className="bp-fresh"
      aria-live="polite"
      title={live ? 'Updating by itself. Click to pause.' : 'Paused. Click to resume.'}
    >
      <span className="bp-mark" style={{ background: tone }} />
      {word && <span style={{ color: stale ? 'var(--color-danger)' : undefined }}>{word}</span>}
      <span>{at ? hms(new Date(at)) : '--:--:--'}</span>
    </button>
  );
}

/**
 * The bar at the top of every admin page: its tabs, if it has any, then how fresh its data is
 * and the page's own action (beside the tabs, under them on phones).
 */
export default function PageBar({ tabs, label, fresh, aside }) {
  return (
    <div className="mb-4 border-[var(--color-border)] sm:flex sm:h-11 sm:items-end sm:border-b">
      {!tabs ? <div className="hidden flex-1 sm:block" /> : (
      <nav aria-label={label} className="flex flex-1 gap-6 border-b border-[var(--color-border)] sm:border-b-0">
        {tabs.map((t) => (
          <NavLink
            key={t.to}
            to={t.to}
            className={(here) =>
              `-mb-px border-b-2 py-2 text-sm ${
                here
                  ? 'border-[var(--color-accent)] text-[var(--color-text-primary)]'
                  : 'border-transparent text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]'
              }`
            }
          >
            {t.label}
          </NavLink>
        ))}
      </nav>
      )}
      {(fresh || aside) && (
        <div className={`flex items-center justify-between gap-3 sm:pt-0 sm:pb-2 ${tabs ? 'pt-3' : ''}`}>
          {fresh && <Freshness fresh={fresh} />}
          {aside}
        </div>
      )}
    </div>
  );
}
