import { useState } from 'preact/hooks';
import { backupStatus } from '../api';
import MonitorHeader from '../components/MonitorHeader.jsx';
import Panel from '../components/Panel.jsx';
import { StateDot } from '../components/Status.jsx';
import { age, ago, sentence } from '../lib/format';
import { usePoll } from '../lib/usePoll';

const POLL_MS = 60_000;

const STATES = {
  healthy: { label: 'Healthy', tone: 'text-green-300' },
  running: { label: 'Running', tone: 'text-[var(--color-text-primary)]' },
  late: { label: 'Late', tone: 'text-amber-300', problem: () => 'An app on another device has stopped sending its data, so the backup holds an old copy.' },
  stale: { label: 'Stale', tone: 'text-red-300', problem: () => 'No backup has finished for a day and a half. Check its timer on the Pi.' },
  failed: { label: 'Failed', tone: 'text-red-300', problem: (s) => sentence(s.error, 'The last run failed.') },
  interrupted: { label: 'Cut off', tone: 'text-red-300', problem: () => 'The last run stopped before it finished: a power cut, or it was killed.' },
};

function size(bytes) {
  if (bytes == null) return '—';
  return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${(bytes / 1e6).toFixed(0)} MB`;
}

function Tile({ label, value, tone = 'text-[var(--color-text-primary)]' }) {
  return (
    <div className="min-w-0 px-2 py-2 first:pl-4 sm:px-4 sm:py-3">
      <dt className="text-xs text-[var(--color-text-muted)] sm:text-sm">{label}</dt>
      <dd className={`text-base font-semibold sm:mt-1 sm:text-2xl ${tone}`}>{value}</dd>
    </div>
  );
}

/** Every app whose data is backed up: the Pi's from the last run, then those that other devices send. */
function appRows(s) {
  const here = (s.databases ?? []).map((d) => ({
    app: d.app,
    device: 'Raspberry Pi',
    state: d.ok && s.ok ? 'up' : 'down',
    when: !d.ok ? 'damaged, not saved' : s.ok ? `saved ${ago(s.finished_at)}` : 'not saved',
  }));
  const away = s.sent.map((a) => ({ ...a, state: a.late ? 'degraded' : 'up', when: `sent to the Pi ${ago(a.at)}` }));
  return [...here, ...away];
}

function Backup({ s }) {
  const { label, tone, problem } = STATES[s.state];
  return (
    <div className="space-y-6">
      <section className="bp-card">
        <dl className="grid grid-cols-4">
          <Tile label="Status" value={label} tone={tone} />
          <Tile label="Last run" value={ago(s.finished_at) || '—'} />
          <Tile label="Snapshots" value={s.snapshot_count ?? '—'} />
          <Tile label="Stored" value={size(s.repo_bytes)} />
        </dl>
        {problem && <p className={`border-t border-[var(--color-border)] px-4 py-3 text-sm ${tone}`}>{problem(s)}</p>}
      </section>
      <Panel flush title="Apps" aside={s.duration_seconds != null && <span className="text-xs text-[var(--color-text-muted)]">last run took {age(s.duration_seconds)}</span>}>
        <ul className="divide-y divide-[var(--color-border)]">
          {appRows(s).map((a) => (
            <li key={`${a.device}/${a.app}`} className="flex items-center gap-3 px-4 py-2.5 text-sm">
              <StateDot state={a.state} />
              <span className="min-w-0 flex-1">
                <span className="block truncate font-mono lowercase text-[var(--color-text-primary)]">{a.app}</span>
                <span className="block text-xs text-[var(--color-text-muted)]">{a.device}</span>
              </span>
              <span className={`text-xs ${{ up: 'text-[var(--color-text-muted)]', degraded: 'text-amber-300', down: 'text-red-300' }[a.state]}`}>{a.when}</span>
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}

/** Whether everything is safe: how the last backup went, and each app's part in it. */
export default function BackupsPage() {
  const [status, setStatus] = useState(null);
  const [error, setError] = useState('');

  usePoll(
    () =>
      backupStatus()
        .then((s) => {
          setStatus(s);
          setError('');
        })
        .catch((e) => setError(sentence(e.body?.detail, 'Couldn’t load the backup status.'))),
    POLL_MS,
  );

  return (
    <div>
      <MonitorHeader />
      {error ? (
        <p className="text-sm text-[var(--color-danger)]">{error}</p>
      ) : !status ? (
        <p className="text-sm text-[var(--color-text-muted)]">Loading…</p>
      ) : !status.available ? (
        <Panel>
          <p className="text-sm text-[var(--color-text-muted)]">No backup has run yet.</p>
        </Panel>
      ) : (
        <Backup s={status} />
      )}
    </div>
  );
}
