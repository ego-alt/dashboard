import { useState } from 'preact/hooks';
import { apiJson } from './api.js';
import { useAuth } from './auth.jsx';
import { NavLink, Redirect, useAddress } from './lib/router.jsx';
import Icon from './components/Icon.jsx';
import LoginPage from './pages/LoginPage.jsx';
import HomePage from './pages/HomePage.jsx';
import BackupsPage from './pages/BackupsPage.jsx';
import ModelsPage from './pages/ModelsPage.jsx';
import MonitorPage from './pages/MonitorPage.jsx';
import UsersPage from './pages/UsersPage.jsx';
import SettingsPage from './pages/SettingsPage.jsx';
import DeployPage from './pages/DeployPage.jsx';

const PAGES = {
  '/': HomePage,
  '/settings': SettingsPage,
  '/admin/monitor': MonitorPage,
  '/admin/monitor/models': ModelsPage,
  '/admin/monitor/backups': BackupsPage,
  '/admin/deploy': DeployPage,
  '/admin/users': UsersPage,
};

// Asks first: once it's off, the Pi stays off until it's unplugged and plugged back in.
function PowerButton() {
  const [state, setState] = useState('idle'); // idle | asking | sent | failed
  async function shutDown() {
    if (!window.confirm('Shut down the Pi? Every app stops, and it stays off until you unplug it and plug it back in.')) return;
    setState('asking');
    try {
      await apiJson('/system/shutdown', { method: 'POST' });
      setState('sent');
    } catch {
      setState('failed');
    }
  }
  const label = { idle: 'Shut down the Pi', asking: 'Asking the Pi…', sent: 'Shutting down…', failed: "Couldn't ask the Pi to shut down" }[state];
  return (
    <>
      {(state === 'sent' || state === 'failed') && (
        <span className="text-sm text-[var(--color-text-muted)]">{state === 'sent' ? 'Shutting down…' : "Couldn't shut down"}</span>
      )}
      <button
        onClick={shutDown}
        disabled={state === 'asking' || state === 'sent'}
        className="btn btn-ghost text-sm"
        title={label}
        aria-label={label}
      >
        <Icon name="power" />
        <span className="hidden md:inline">Shut down</span>
      </button>
    </>
  );
}

function navItems(user) {
  return [
    { to: '/', label: 'Services' },
    user?.is_admin && { to: '/admin/monitor', label: 'Monitor', within: true },
    user?.is_admin && { to: '/admin/deploy', label: 'Deploy' },
    user?.is_admin && { to: '/admin/users', label: 'Users' },
    { to: '/settings', label: 'Settings' },
  ].filter(Boolean);
}

function TopBar() {
  const { user, logout } = useAuth();
  const linkCls = (here) => `bp-nav-link${here ? ' bp-nav-link-active' : ''}`;
  return (
    <header className="bp-topbar">
      {/* One row: tabs at the left edge, account at the right edge. On phones
          the tabs move to the bottom bar. */}
      <div className="mx-auto flex h-[54px] max-w-7xl items-center gap-4 px-4">
        <span className="bp-brand">Home</span>
        <nav className="hidden -ml-2 gap-1 sm:flex">
          {navItems(user).map((n) => (
            <NavLink key={n.to} to={n.to} within={n.within} className={linkCls}>
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="ml-auto flex min-w-0 items-center gap-1">
          <span className="mr-2 truncate text-sm text-[var(--color-text-muted)]">
            {user?.display_name || user?.username}
          </span>
          {user?.is_admin && <PowerButton />}
          <button
            onClick={logout}
            className="btn btn-ghost -mr-2"
          >
            <Icon name="signOut" />
            Sign out
          </button>
        </div>
      </div>
    </header>
  );
}

// Phones: the page nav as a bar along the bottom, in thumb reach.
function BottomNav() {
  const { user } = useAuth();
  return (
    <nav
      className="bp-bottombar fixed inset-x-0 bottom-0 z-30 flex sm:hidden"
      style={{ paddingBottom: 'env(safe-area-inset-bottom)' }}
    >
      {navItems(user).map((n) => (
        <NavLink
          key={n.to}
          to={n.to}
          within={n.within}
          className={(here) =>
            `flex-1 py-3 text-center text-sm ${
              here ? 'text-[var(--color-accent)]' : 'text-[var(--color-text-muted)]'
            }`
          }
        >
          {n.label}
        </NavLink>
      ))}
    </nav>
  );
}

function Shell({ children }) {
  return (
    <div className="min-h-screen">
      <TopBar />
      {/* Narrows to make room when a side pane (the logs) is open. */}
      <div className="bp-main-wrap">
        <main className="mx-auto max-w-7xl px-4 pt-4 pb-32 sm:pt-6 sm:pb-6">{children}</main>
      </div>
      <BottomNav />
    </div>
  );
}

/** The page at this address, once it's known who's asking. An unknown address shows Services. */
export default function App() {
  const { user } = useAuth();
  const { pathname, search } = useAddress();
  if (pathname === '/login') return <LoginPage pages={PAGES} />;
  if (user === undefined)
    return <div className="flex min-h-screen items-center justify-center text-[var(--color-text-muted)]">Loading…</div>;
  if (user === null) return <Redirect to={`/login?next=${encodeURIComponent(pathname + search)}`} />;
  if (pathname.startsWith('/admin/') && !user.is_admin) return <Redirect to="/" />;
  const Page = PAGES[pathname] ?? HomePage;
  return (
    <Shell>
      <Page />
    </Shell>
  );
}
