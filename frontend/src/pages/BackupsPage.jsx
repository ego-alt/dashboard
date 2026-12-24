import { useState } from 'preact/hooks';
import { backupStatus } from '../api';
import MonitorHeader from '../components/MonitorHeader.jsx';
import Panel from '../components/Panel.jsx';
import { StateLabel } from '../components/Status.jsx';
import Table from '../components/Table.jsx';
import Total from '../components/Total.jsx';
import { age, ago, sentence } from '../lib/format';
import { usePoll } from '../lib/usePoll';

const POLL_MS = 60_000;

const STATES = {
  healthy: { label: 'Healthy' },
  running: { label: 'Running' },
  late: { label: 'Late', problem: () => 'An app on another device has stopped sending its data, so the backup holds an old copy.' },
  stale: { label: 'Stale', problem: () => 'No backup has finished for a day and a half. Check its timer on the Pi.' },
  failed: { label: 'Failed', problem: (s) => sentence(s.error, 'The last run failed.') },
  interrupted: { label: 'Cut off', problem: () => 'The last run stopped before it finished: a power cut, or it was killed.' },
};

const COLUMNS = [
  { key: 'app', label: 'App' },
  { key: 'device', label: 'Device', wide: true },
  { key: 'state', label: 'State' },
  { key: 'copied', label: 'Last copy' },
];

function size(bytes) {
  if (bytes == null) return '—';
  return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${(bytes / 1e6).toFixed(0)} MB`;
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

  const { label, problem } = STATES[s?.state] ?? {};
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
            <section className="bp-card grid grid-cols-4">
              <Total label="Status" value={label} note="every night" />
              <Total label="Last run" value={ago(s.finished_at) || '—'} note={s.duration_seconds != null && `took ${age(s.duration_seconds)}`} />
              <Total label="Snapshots" value={s.snapshot_count ?? '—'} note="kept" />
              <Total label="Stored" value={size(s.repo_bytes)} note="encrypted, off site" />
            </section>
            <Panel flush title="By app">
              <Table columns={COLUMNS} rows={appRows(s)} />
            </Panel>
          </>
        )}
      </div>
    </div>
  );
}
