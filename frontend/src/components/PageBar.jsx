import { NavLink } from '../lib/router.jsx';

export const MONITOR = [
  { to: '/admin/monitor', label: 'Devices' },
  { to: '/admin/monitor/models', label: 'Models' },
  { to: '/admin/monitor/backups', label: 'Backups' },
];

/** A page's tabs, on a line. They start where a page's first card would, under the top bar. */
export default function PageBar({ tabs }) {
  return (
    <div className="mb-4 flex gap-3 border-b border-[var(--color-border)]">
      <nav aria-label="Monitor" className="flex gap-6">
        {tabs.map((t) => (
          <NavLink
            key={t.to}
            to={t.to}
            className={(here) =>
              `bp-tab -mb-px border-b-2 pb-2 text-sm ${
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
