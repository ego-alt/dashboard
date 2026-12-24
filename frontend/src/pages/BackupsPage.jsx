import { useState } from 'preact/hooks';
import { backupStatus } from '../api';
import MonitorHeader from '../components/MonitorHeader.jsx';
import Panel from '../components/Panel.jsx';
import { StateLabel } from '../components/Status.jsx';
import Table from '../components/Table.jsx';
import { age, ago, sentence } from '../lib/format';
import { usePoll } from '../lib/usePoll';

const POLL_MS = 60_000;

const STATES = {
  healthy: { state: 'up' },
  running: { state: 'starting' },
  late: { state: 'degraded', problem: () => 'Data from another device is more than a day old.' },
  stale: { state: 'down', problem: () => 'No backup in the last 36 h. Check the timer on the Pi.' },
  failed: { state: 'down', problem: (s) => sentence(s.error, 'The last run failed.') },
  interrupted: { state: 'down', problem: () => 'Last run cut off: power loss, or killed.' },
};

const COLUMNS = [
  { key: 'app', label: 'App' },
  { key: 'device', label: 'Device', wide: true },
  { key: 'state', label: 'State' },
  { key: 'copied', label: 'Last copy' },
];

function size(bytes) {
  return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${(bytes / 1e6).toFixed(0)} MB`;
}

/** "5 h ago · 4 min · 21 snapshots · 18.4 GB", leaving out what isn't known. */
function summary(s) {
  return [
    ago(s.finished_at),
    s.duration_seconds != null && age(s.duration_seconds),
    s.snapshot_count != null && `${s.snapshot_count} snapshots`,
    s.repo_bytes != null && size(s.repo_bytes),
  ].filter(Boolean).join(' · ');
}

/** Every app whose data is backed up: the Pi's from the last run, then those that other devices send. */
function appRows(s) {
  const row = (app, device, state, label, at) => ({
    id: `${device}/${app}`, app, device, state: <StateLabel state={state} label={label} />, copied: ago(at) || '—',
  });
  return [
    ...(s.databases ?? []).map((d) => {
      const saved = d.ok && s.ok;
      return row(d.app, 'Raspberry Pi', saved ? 'up' : 'down', saved ? 'saved' : d.ok ? 'not saved' : 'damaged', saved && s.finished_at);
    }),
    ...s.sent.map((a) => row(a.app, a.device, a.late ? 'degraded' : 'up', a.late ? 'late' : 'saved', a.at)),
  ];
}

/** Whether everything is safe: how the last backup went, and each app's part in it. */
export default function BackupsPage() {
  const [s, setStatus] = useState(null);
  const [error, setError] = useState('');

  usePoll(
    () =>
      backupStatus()
        .then((status) => {
          setStatus(status);
          setError('');
        })
        .catch((e) => setError(sentence(e.body?.detail, 'Couldn’t load the backup status.'))),
    POLL_MS,
  );

  const { state, problem } = STATES[s?.state] ?? {};
  return (
    <div>
      <MonitorHeader />
      <div className="space-y-6">
        {error && <p className="text-sm text-[var(--color-danger)]">{error}</p>}
        {!s ? (
          !error && <p className="text-sm text-[var(--color-text-muted)]">Loading…</p>
        ) : !s.available ? (
          <Panel>
            <p className="text-sm text-[var(--color-text-muted)]">No backup has run yet.</p>
          </Panel>
        ) : (
          <>
            {problem && <p className="text-sm text-[var(--color-danger)]">{problem(s)}</p>}
            <Panel flush title="Last backup" description={<span className="font-mono text-xs">{summary(s)}</span>} aside={<StateLabel state={state} label={s.state} />}>
              <Table columns={COLUMNS} rows={appRows(s)} />
            </Panel>
          </>
        )}
      </div>
    </div>
  );
}
