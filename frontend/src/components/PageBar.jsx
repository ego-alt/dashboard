import { createContext } from 'preact';
import { useContext, useEffect, useState } from 'preact/hooks';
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

const Shown = createContext(null);

/** Holds what the page on screen says of its data's freshness, for the top bar to show. */
export function FreshnessSlot({ children }) {
  const slot = useState(null);
  return <Shown.Provider value={slot}>{children}</Shown.Provider>;
}

/** The top bar's readout: how fresh the page's data is, when the page updates by itself. */
export function PageFreshness() {
  const [fresh] = useContext(Shown);
  return fresh ? <Freshness fresh={fresh} /> : null;
}

/** An admin page's bar: its tabs, on a line, when it has any. Its data's freshness shows in
 * the top bar, the same place on every page. */
export default function PageBar({ tabs, fresh }) {
  const [, show] = useContext(Shown);
  useEffect(() => { show(fresh || null); }, [show, fresh]);
  useEffect(() => () => show(null), [show]);
  if (!tabs) return null;
  return (
    <div className="mb-4 flex h-11 items-end gap-3 border-b border-[var(--color-border)]">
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
    </div>
  );
}
