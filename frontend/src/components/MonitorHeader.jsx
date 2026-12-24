import { NavLink } from 'react-router-dom';
import PageHeader from './PageHeader.jsx';

const TABS = [
  { to: '/admin/monitor', label: 'Devices' },
  { to: '/admin/monitor/models', label: 'Models' },
  { to: '/admin/monitor/backups', label: 'Backups' },
];

/** Monitor's heading and its tabs, on each of its pages. */
export default function MonitorHeader({ aside }) {
  return (
    <PageHeader title="Monitor" aside={aside}>
      <nav aria-label="Monitor" className="mt-1 flex gap-5 border-b border-[var(--color-border)]">
        {TABS.map((t) => (
          <NavLink
            key={t.to}
            to={t.to}
            end
            className={({ isActive }) =>
              `-mb-px border-b-2 py-2 text-sm ${
                isActive
                  ? 'border-[var(--color-accent)] text-[var(--color-text-primary)]'
                  : 'border-transparent text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]'
              }`
            }
          >
            {t.label}
          </NavLink>
        ))}
      </nav>
    </PageHeader>
  );
}
