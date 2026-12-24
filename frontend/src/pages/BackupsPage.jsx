import { useCallback, useEffect, useState } from 'react';
import { backupStatus } from '../api';
import MonitorHeader from '../components/MonitorHeader.jsx';
import Panel from '../components/Panel.jsx';

function fmtAge(s) {
  if (s == null) return '—';
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

function fmtBytes(b) {
  if (b == null) return '—';
  return b >= 1e9 ? `${(b / 1e9).toFixed(2)} GB` : `${(b / 1e6).toFixed(0)} MB`;
}

function Backups() {
  const [s, setS] = useState(null);
  const [err, setErr] = useState('');

  // Backups run nightly, so this isn't on the 5s poll — fetched on mount and
  // on demand via the Refresh button (the only card that still needs one).
  const load = useCallback(() => {
    backupStatus()
      .then((data) => {
        setS(data);
        setErr('');
      })
      .catch((e) => setErr(e.body?.detail || 'Couldn’t load the backup status.'));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const card = (body, badge = null) => (
    <Panel
      title="Last backup"
      aside={
        <>
          {badge}
          <button onClick={load} className="btn-link text-xs">
            Refresh
          </button>
        </>
      }
    >
      {body}
    </Panel>
  );

  if (err)
    return card(<p className="text-sm text-[var(--color-danger)]">{err}</p>);
  if (!s)
    return card(<p className="text-sm text-[var(--color-text-muted)]">Loading…</p>);
  if (!s.available)
    return card(<p className="text-sm text-[var(--color-text-muted)]">No backup has run yet.</p>);

  const problem = {
    interrupted: 'The last run stopped before it finished (a power cut, or it was killed).',
    failed: s.error || 'The last run failed.',
    stale: 'Last backup is stale — check the timer on the Pi.',
  }[s.state];
  const pill = s.state === 'healthy'
    ? 'bg-green-500/15 text-green-300'
    : s.state === 'running'
      ? 'bg-[var(--color-bg-inset)] text-[var(--color-text-secondary)]'
      : 'bg-red-500/15 text-red-300';

  return (
    card(
      <>
        {Array.isArray(s.databases) && s.databases.length > 0 && (
          <div className="mb-3 flex flex-wrap gap-2">
            {s.databases.map((d) => (
              <span
                key={d.app}
                className={`rounded-full px-2 py-0.5 text-xs ${
                  d.ok ? 'bg-[var(--color-bg-inset)] text-[var(--color-text-secondary)]' : 'bg-red-500/15 text-red-300'
                }`}
              >
                {d.app} {d.ok ? '✓' : '✗'}
              </span>
            ))}
          </div>
        )}
        <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-4">
          <div>
            <dt className="text-[var(--color-text-muted)]">Last run</dt>
            <dd className="text-[var(--color-text-primary)]">{fmtAge(s.age_seconds)}</dd>
          </div>
          <div>
            <dt className="text-[var(--color-text-muted)]">Duration</dt>
            <dd className="text-[var(--color-text-primary)]">
              {s.duration_seconds != null ? `${s.duration_seconds}s` : '—'}
            </dd>
          </div>
          <div>
            <dt className="text-[var(--color-text-muted)]">Snapshots</dt>
            <dd className="text-[var(--color-text-primary)]">{s.snapshot_count ?? '—'}</dd>
          </div>
          <div>
            <dt className="text-[var(--color-text-muted)]">Repo size</dt>
            <dd className="text-[var(--color-text-primary)]">{fmtBytes(s.repo_bytes)}</dd>
          </div>
        </dl>
        {problem && <p className="mt-3 text-sm text-[var(--color-danger)]">{problem}</p>}
      </>,
      <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${pill}`}>{s.state}</span>,
    )
  );
}

export default function BackupsPage() {
  return (
    <div>
      <MonitorHeader />
      <Backups />
    </div>
  );
}
