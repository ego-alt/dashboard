import { useCallback, useEffect, useState } from 'preact/hooks';
import { backupStatus } from '../api';
import MonitorHeader from '../components/MonitorHeader.jsx';
import Panel from '../components/Panel.jsx';
import { age, ago, sentence } from '../lib/format';

function fmtBytes(b) {
  if (b == null) return '—';
  return b >= 1e9 ? `${(b / 1e9).toFixed(2)} GB` : `${(b / 1e6).toFixed(0)} MB`;
}

export default function BackupsPage() {
  const [s, setS] = useState(null);
  const [err, setErr] = useState('');

  const load = useCallback(() => {
    backupStatus()
      .then((data) => {
        setS(data);
        setErr('');
      })
      .catch((e) => setErr(sentence(e.body?.detail, 'Couldn’t load the backup status.')));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const card = (body, badge = null) => (
    <div>
      <MonitorHeader />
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
    </div>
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

  return card(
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
          <dd className="text-[var(--color-text-primary)]">{s.age_seconds == null ? '—' : `${age(s.age_seconds)} ago`}</dd>
        </div>
        <div>
          <dt className="text-[var(--color-text-muted)]">Duration</dt>
          <dd className="text-[var(--color-text-primary)]">
            {s.duration_seconds != null ? age(s.duration_seconds) : '—'}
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
      {s.devices.length > 0 && (
        <dl className="mt-4 space-y-1 border-t border-[var(--color-border)] pt-3 text-sm">
          {s.devices.map((d) => (
            <div key={d.name} className="flex justify-between gap-4">
              <dt className="text-[var(--color-text-primary)]">{d.name}</dt>
              <dd className={d.late ? 'text-[var(--color-danger)]' : 'text-[var(--color-text-muted)]'}>data sent {ago(d.at)}</dd>
            </div>
          ))}
        </dl>
      )}
      {problem && <p className="mt-3 text-sm text-[var(--color-danger)]">{problem}</p>}
    </>,
    <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${pill}`}>{s.state}</span>,
  );
}
