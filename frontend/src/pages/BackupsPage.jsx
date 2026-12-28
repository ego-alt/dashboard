import { useState } from 'preact/hooks';
import { backupStatus } from '../api';
import PageBar, { MONITOR } from '../components/PageBar.jsx';
import Panel from '../components/Panel.jsx';
import Readings from '../components/Readings.jsx';
import { StateLabel } from '../components/Status.jsx';
import Table from '../components/Table.jsx';
import { ago, sentence } from '../lib/format';
import { useFreshness, usePoll } from '../lib/usePoll';
import { useKept } from '../lib/useKept';

const POLL_MS = 60_000;

const STATES = {
  healthy: { state: 'up' },
  running: { state: 'starting' },
  late: { state: 'degraded', problem: () => 'Data from another device is more than a day old.' },
  stale: { state: 'down', problem: () => 'No backup in the last 36 h. Check the timer on the Pi.' },
  failed: { state: 'down', problem: (s) => sentence(s.error, 'The last run failed.') },
  interrupted: { state: 'down', label: 'cut off', problem: () => 'Last run cut off: power loss, or killed.' },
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

/** How the last run went and what's kept. */
function readings(s) {
  return [
    ['State', <StateLabel state={STATES[s.state].state} label={STATES[s.state].label ?? s.state} />],
    ['Last run', ago(s.finished_at) || '—'],
    ['Snapshots', s.snapshot_count ?? '—'],
    ['Stored', size(s.repo_bytes)],
  ];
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
  const [s, setStatus] = useKept('backups', null);
  const [error, setError] = useState('');
  const fresh = useFreshness(POLL_MS);

  usePoll(
    () =>
      backupStatus()
        .then((status) => {
          setStatus(status);
          setError('');
          fresh.done();
        })
        .catch((e) => {
          setError(sentence(e.body?.detail, 'Couldn’t load the backup status.'));
          fresh.fail();
        }),
    POLL_MS,
    fresh.live,
  );

  const { problem } = STATES[s?.state] ?? {};
  return (
    <div>
      <PageBar tabs={MONITOR} label="Monitor" fresh={fresh} />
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
            <section className="bp-card overflow-hidden">
              <Readings items={readings(s)} />
              <Table columns={COLUMNS} rows={appRows(s)} />
            </section>
          </>
        )}
      </div>
    </div>
  );
}
