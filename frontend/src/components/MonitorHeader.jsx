import { NavLink } from '../lib/router.jsx';

const TABS = [
  { to: '/admin/monitor', label: 'Devices' },
  { to: '/admin/monitor/models', label: 'Models' },
  { to: '/admin/monitor/backups', label: 'Backups' },
];

/** Monitor's tabs, on each of its pages, with a page's own controls beside them (under them on phones). */
export default function MonitorHeader({ aside }) {
  return (
    <div className="mb-4 border-[var(--color-border)] sm:flex sm:h-11 sm:items-end sm:border-b">
      <nav aria-label="Monitor" className="flex flex-1 gap-5 border-b border-[var(--color-border)] sm:border-b-0">
        {TABS.map((t) => (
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
      {aside && <div className="flex items-center justify-between gap-3 pt-3 sm:pt-0 sm:pb-2">{aside}</div>}
    </div>
  );
}
