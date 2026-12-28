import { useState } from 'preact/hooks';
import { apiJson } from './api.js';
import { useAuth } from './auth.jsx';
import { NavLink, Redirect, useAddress } from './lib/router.jsx';
import Freshness from './components/Freshness.jsx';
import { LiveProvider } from './lib/live.jsx';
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

// Closed-door "sign out" glyph — matches the door icon the calendar/library apps use.
function DoorIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" className="h-5 w-5" aria-hidden>
      <path
        d="M6 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16M4 21h16"
        stroke="currentColor"
        stroke-width="1.75"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
      <circle cx="15" cy="12.5" r="1.1" fill="currentColor" />
    </svg>
  );
}

// Power glyph, drawn like the door: shuts the Pi down (admins only).
function PowerIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" className="h-5 w-5" aria-hidden>
      <path
        d="M12 3v8M6.6 6.6a8 8 0 1 0 10.8 0"
        stroke="currentColor"
        stroke-width="1.75"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </svg>
  );
}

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
        <span className="bp-bar-text text-sm text-[var(--color-text-muted)]">{state === 'sent' ? 'Shutting down…' : "Couldn't shut down"}</span>
      )}
      <button
        onClick={shutDown}
        disabled={state === 'asking' || state === 'sent'}
        className="btn btn-ghost"
        title={label}
        aria-label={label}
      >
        <PowerIcon />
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
    <header className="bp-topbar h-[var(--bar-h)]">
      {/* One row: the pages and how fresh this one is at the left, the account at the right.
          On phones the pages move to the bottom bar. */}
      <div className="flex h-full items-center gap-4 px-4 sm:px-6">
        <span className="bp-brand">Home</span>
        <nav className="hidden gap-1 sm:flex">
          {navItems(user).map((n) => (
            <NavLink key={n.to} to={n.to} within={n.within} className={linkCls}>
              {n.label}
            </NavLink>
          ))}
        </nav>
        <Freshness />
        <div className="ml-auto flex items-center gap-3">
          <span className="bp-bar-text text-sm text-[var(--color-text-muted)]">
            {user?.display_name || user?.username}
          </span>
          {user?.is_admin && <PowerButton />}
          <button
            onClick={logout}
            className="btn btn-ghost"
            title="Sign out"
            aria-label="Sign out"
          >
            <DoorIcon />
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
        <main className="mx-auto max-w-5xl px-4 pt-4 pb-[var(--clear-nav)] sm:py-6">{children}</main>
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
    <LiveProvider>
      <Shell>
        <Page />
      </Shell>
    </LiveProvider>
  );
}
