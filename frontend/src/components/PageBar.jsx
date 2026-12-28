import { NavLink } from '../lib/router.jsx';
import { StateDot } from './Status.jsx';

export const MONITOR = [
  { to: '/admin/monitor', label: 'Devices' },
  { to: '/admin/monitor/models', label: 'Models' },
  { to: '/admin/monitor/backups', label: 'Backups' },
];

const hms = (t) => [t.getHours(), t.getMinutes(), t.getSeconds()].map((n) => String(n).padStart(2, '0')).join(':');

/** When the page's data last came in: a square mark and the time. A click pauses or resumes the page. */
function Freshness({ fresh }) {
  const { live, stale, at, toggle } = fresh;
  const [state, word] = stale ? ['down', 'stale'] : live ? ['up', ''] : ['idle', 'paused'];
  return (
    <button
      type="button"
      onClick={toggle}
      className="bp-fresh"
      aria-live="polite"
      title={live ? 'Updating by itself. Click to pause.' : 'Paused. Click to resume.'}
    >
      <StateDot state={state} />
      {word && <span className={stale ? 'text-[var(--color-danger)]' : ''}>{word}</span>}
      <span>{at ? hms(new Date(at)) : '--:--:--'}</span>
    </button>
  );
}

/** The bar at the top of every admin page: its tabs, if it has any, and how fresh its data is. */
export default function PageBar({ tabs, fresh }) {
  return (
    <div className="mb-4 flex h-11 items-end gap-3 border-b border-[var(--color-border)]">
      {tabs && (
      <nav aria-label="Monitor" className="flex gap-6">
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
      {fresh && <div className="ml-auto py-2"><Freshness fresh={fresh} /></div>}
    </div>
  );
}
