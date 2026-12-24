import { useCallback, useEffect, useState } from 'preact/hooks';
import { backupStatus } from '../api';
import MonitorHeader from '../components/MonitorHeader.jsx';
import Loading from '../components/Loading.jsx';
import Panel from '../components/Panel.jsx';
import Problem from '../components/Problem.jsx';
import { age, sentence } from '../lib/format';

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
        description="The Pi copies every app’s data each night."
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
    return card(<Problem onRetry={load}>{err}</Problem>);
  if (!s)
    return card(<Loading />);
  if (!s.available)
    return card(<p className="text-sm text-[var(--color-text-muted)]">No backup has run yet.</p>);

  const problem = {
    interrupted: 'The last run stopped before it finished (a power cut, or it was killed).',
    failed: s.error || 'The last run failed.',
    stale: 'The nightly backup hasn’t run. Check its timer on the Pi.',
  }[s.state];
  const pill = s.state === 'healthy'
    ? 'bg-[var(--color-ok)]/10 text-[var(--color-ok)]'
    : s.state === 'running'
      ? 'bg-[var(--color-bg-inset)] text-[var(--color-text-secondary)]'
      : 'bg-[var(--color-danger)]/10 text-[var(--color-danger)]';

  return card(
    <>
      {Array.isArray(s.databases) && s.databases.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-2">
          {s.databases.map((d) => (
            <span
              key={d.app}
              className={`rounded px-2 py-0.5 text-xs ${
                d.ok ? 'bg-[var(--color-bg-inset)] text-[var(--color-text-secondary)]' : 'bg-[var(--color-danger)]/10 text-[var(--color-danger)]'
              }`}
            >
              {sentence(d.app).slice(0, -1)} {d.ok ? '' : 'failed'}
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
          <dt className="text-[var(--color-text-muted)]">Copies kept</dt>
          <dd className="text-[var(--color-text-primary)]">{s.snapshot_count ?? '—'}</dd>
        </div>
        <div>
          <dt className="text-[var(--color-text-muted)]">Size of all copies</dt>
          <dd className="text-[var(--color-text-primary)]">{fmtBytes(s.repo_bytes)}</dd>
        </div>
      </dl>
      {problem && <p className="mt-3 text-sm text-[var(--color-danger)]">{problem}</p>}
    </>,
    <span className={`rounded px-2 py-0.5 text-xs font-medium ${pill}`}>{s.state === 'stale' ? 'overdue' : s.state}</span>,
  );
}
