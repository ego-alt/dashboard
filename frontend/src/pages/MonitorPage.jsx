import { useCallback, useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { navigate, useAddress } from '../lib/router.jsx';
import { apiJson, containerAction, deviceLogs, listDevices, uptime } from '../api';
import { useAuth } from '../auth.jsx';
import LogsDrawer from '../components/LogsDrawer.jsx';
import AddDevice from '../components/AddDevice.jsx';
import DeviceCard from '../components/DeviceCard.jsx';
import MonitorHeader from '../components/MonitorHeader.jsx';
import ReportedDevice from '../components/ReportedDevice.jsx';
import ServiceTable from '../components/ServiceTable.jsx';
import { PROBLEM_RANK } from '../lib/state';
import { age, secondsSince, sentence } from '../lib/format';
import { useNow, usePoll } from '../lib/usePoll';

const POLL_MS = 5000;
// On first load, take a second sample this soon after the first so CPU%
// (which needs two reads) shows at once instead of after a full poll interval.
const WARM_MS = 1000;
// Data older than this many poll intervals is shown as stale.
const STALE_AFTER = 3;
const UPTIME_POLL_MS = 60_000;
// Devices report once a minute.
const DEVICES_POLL_MS = 15_000;

function fmtMem(c) {
  if (c.state === 'down' || c.mem_used_mb == null) return null;
  const used =
    c.mem_used_mb >= 1024
      ? `${(c.mem_used_mb / 1024).toFixed(1)} GB`
      : `${Math.round(c.mem_used_mb)} MB`;
  return c.mem_percent != null ? `${used} (${c.mem_percent.toFixed(0)}%)` : used;
}

const VERBS = {
  start: { pending: 'starting…', done: 'started' },
  stop: { pending: 'stopping…', done: 'stopped' },
  restart: { pending: 'restarting…', done: 'restarted' },
};

const CONFIRM = {
  stop: (n) => `Stop ${n}? Anyone using it will be cut off until it's started again.`,
  restart: (n) => `Restart ${n}? It will be unavailable for a few seconds.`,
};

/** Problems first, then the hub's services, then infrastructure. */
function sortContainers(rows) {
  return [...rows].sort(
    (a, b) =>
      (PROBLEM_RANK[a.state] ?? 2) - (PROBLEM_RANK[b.state] ?? 2) ||
      (b.hub ? 1 : 0) - (a.hub ? 1 : 0) ||
      a.title.localeCompare(b.title),
  );
}

function uptimeText(c, now) {
  const s = secondsSince(c.since, now);
  const word = c.state === 'down' ? 'down' : 'up';
  return s == null ? (word === 'down' ? word : '') : `${word} ${age(s)}`;
}

function cpuText(c) {
  if (c.state === 'down' || c.cpu_percent == null) return null;
  if (c.cpu_percent > 0 && c.cpu_percent < 0.1) return '<0.1 %';
  return `${c.cpu_percent.toFixed(1)} %`;
}

export default function MonitorPage() {
  const { user } = useAuth();
  const isAdmin = !!user?.is_admin;
  const [adding, setAdding] = useState(false);
  const { pathname, searchParams } = useAddress();
  const [containers, setContainers] = useState(null);
  const [error, setError] = useState('');
  const [updatedAt, setUpdatedAt] = useState(null);
  const [live, setLive] = useState(true);
  const [pending, setPending] = useState({}); // id → verb in flight
  const [notice, setNotice] = useState('');
  const [uptime24, setUptime24] = useState(null);
  const [host, setHost] = useState(null);
  const [hostError, setHostError] = useState('');
  const [devices, setDevices] = useState([]);
  const [devicesError, setDevicesError] = useState('');
  const now = useNow(1000);
  // Previous stats snapshot ({ ts, byId }) — successive reads are diffed into
  // CPU% (the backend returns raw cumulative counters).
  const prevRef = useRef(null);

  // One stats read → diff against the previous snapshot → update rows.
  const sampleStats = useCallback(async () => {
    try {
      const withStats = await apiJson('/containers?stats=1');
      const ts = Date.now();
      const prev = prevRef.current;
      const dt = prev ? (ts - prev.ts) / 1000 : 0;
      const rows = withStats.map((c) => {
        const p = prev?.byId?.[c.id];
        if (p && dt > 0 && c.cpu_total != null) {
          // CPU% from the delta, mirroring `docker stats`. Guards on positive
          // deltas, so a container restart (counter reset) reads 0, not negative.
          const cpuDelta = c.cpu_total - p.cpu;
          const sysDelta = c.system_cpu - p.sys;
          const cpuPct =
            sysDelta > 0 && cpuDelta > 0 ? (cpuDelta / sysDelta) * (c.online_cpus || 1) * 100 : 0;
          return { ...c, cpu_percent: cpuPct };
        }
        return c;
      });
      prevRef.current = {
        ts,
        byId: Object.fromEntries(
          withStats
            .filter((c) => c.cpu_total != null)
            .map((c) => [
              c.id,
              { cpu: c.cpu_total, sys: c.system_cpu },
            ]),
        ),
      };
      setContainers(rows);
      setUpdatedAt(ts);
      setError('');
    } catch (err) {
      setError(sentence(err.body?.detail, 'Couldn’t reach the dashboard.'));
    }
  }, []);

  // Fast first paint: metadata before the per-container stats, then a warm
  // second read so CPU% shows within a second, not after 5 s.
  useEffect(() => {
    apiJson('/containers')
      .then((rows) => setContainers((cur) => cur ?? rows))
      .catch(() => {});
    const id = setTimeout(sampleStats, WARM_MS);
    return () => clearTimeout(id);
  }, [sampleStats]);

  usePoll(sampleStats, POLL_MS, live);
  usePoll(
    () =>
      apiJson('/stats/system')
        .then((h) => {
          setHost(h);
          setHostError('');
        })
        .catch(() => setHostError('Couldn’t load the Pi’s readings.')),
    POLL_MS,
    live,
  );
  const loadDevices = useCallback(
    () =>
      listDevices()
        .then((d) => {
          setDevices(d);
          setDevicesError('');
        })
        .catch(() => setDevicesError('Couldn’t load the other devices.')),
    [],
  );
  usePoll(loadDevices, DEVICES_POLL_MS, live);
  usePoll(
    () => uptime(1).then(setUptime24).catch(() => {}),
    UPTIME_POLL_MS,
    true,
  );

  const sorted = useMemo(() => (containers ? sortContainers(containers) : []), [containers]);

  // ?logs=<name> (from a Services tile) opens that container's logs.
  const logsName = searchParams.get('logs');
  const logsFor = logsName ? sorted.find((c) => c.name === logsName) : null;
  const [deviceApp, setDeviceApp] = useState(null);   // {id, name} of the app on a device whose logs are open
  const openLogs = useCallback((c) => {
    setDeviceApp(null);
    navigate(`${pathname}?logs=${encodeURIComponent(c.name)}`, { replace: true });
  }, [pathname]);
  const closeLogs = useCallback(() => navigate(pathname, { replace: true }), [pathname]);
  const openDeviceLogs = useCallback((d, s) => {
    closeLogs();
    setDeviceApp({ id: d.id, name: s.name });
  }, [closeLogs]);
  const fetchDeviceLogs = useCallback(async () => (await deviceLogs(deviceApp.id, deviceApp.name)).text, [deviceApp]);

  useEffect(() => {
    if (!notice) return undefined;
    const id = setTimeout(() => setNotice(''), 6000);
    return () => clearTimeout(id);
  }, [notice]);

  async function action(c, verb) {
    if (CONFIRM[verb] && !window.confirm(CONFIRM[verb](c.title))) return;
    setPending((p) => ({ ...p, [c.id]: verb }));
    setNotice('');
    try {
      await containerAction(c.id, verb);
      setNotice(`${c.title} ${VERBS[verb].done}.`);
      setError('');
    } catch (err) {
      setError(`Couldn’t ${verb} ${c.title}: ${err.body?.detail || 'no response'}`);
    } finally {
      await sampleStats();
      setPending((p) => {
        const next = { ...p };
        delete next[c.id];
        return next;
      });
    }
  }

  const ageS = updatedAt ? (now - updatedAt) / 1000 : null;
  const stale = !!error || (live && ageS != null && ageS > (STALE_AFTER * POLL_MS) / 1000);
  const freshness =
    updatedAt == null
      ? ''
      : stale
        ? `stale · last update ${age(ageS)} ago`
        : live
          ? `updated ${age(ageS)} ago`
          : `paused · last update ${age(ageS)} ago`;

  const upCount = sorted.filter((c) => c.state === 'up').length;
  const piState = error ? 'unknown' : (sorted[0]?.state ?? 'unknown');

  const row = (c) => {
    const act = (verb, label) => [label, () => action(c, verb), !!pending[c.id]];
    const running = [c.hub && act('stop', 'Stop'), act('restart', 'Restart')].filter(Boolean);
    return {
      name: c.name, title: c.title, minor: !c.hub, state: c.state, detail: `docker: ${c.status}`,
      pending: pending[c.id] && VERBS[pending[c.id]].pending,
      uptime: uptimeText(c, now), restarts: c.restart_count,
      cpu: cpuText(c), memory: fmtMem(c),
      onLogs: () => openLogs(c),
      actions: !isAdmin ? [] : c.status === 'running' ? running : [act('start', 'Start')],
    };
  };

  return (
    <div>
      <MonitorHeader
        aside={
          <>
            <span
              className={`hidden text-xs sm:inline ${stale ? 'text-[var(--color-danger)]' : 'text-[var(--color-text-muted)]'}`}
              aria-live="polite"
            >
              {freshness}
            </span>
            <button
              onClick={() => setLive((v) => !v)}
              className={`btn text-sm ${
                stale
                  ? 'border-red-500/40 bg-red-500/10 text-red-300'
                  : live
                    ? 'border-green-500/40 bg-green-500/10 text-green-300'
                    : 'btn-secondary'
              }`}
              title={live ? `Live: refreshing every ${POLL_MS / 1000} s. Click to pause.` : 'Paused. Click to resume.'}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  stale ? 'bg-red-500' : live ? 'bg-green-500' : 'bg-[var(--color-text-muted)]'
                }`}
              />
              {stale ? 'Stale' : live ? 'Live' : 'Paused'}
            </button>
            {isAdmin && !adding && <button className="btn btn-primary" onClick={() => setAdding(true)}>Add a device</button>}
          </>
        }
      />

      <div className="space-y-6">
      {adding && <AddDevice onAdded={loadDevices} onClose={() => setAdding(false)} />}
      <DeviceCard
        name="Raspberry Pi"
        state={piState}
        note={containers ? `${upCount} of ${sorted.length} up` : 'Loading…'}
        metrics={host}
        message={hostError || 'Loading…'}
        stale={stale || !!hostError}
      >
        {notice && <p className="px-4 pt-3 text-sm text-[var(--color-text-secondary)]" aria-live="polite">{notice}</p>}
        {error && <p className="px-4 pt-3 text-sm text-[var(--color-danger)]">{error}</p>}
        {containers === null ? (
          <p className="px-4 py-6 text-[var(--color-text-muted)]">{error ? '' : 'Loading containers…'}</p>
        ) : sorted.length === 0 ? (
          <p className="px-4 py-6 text-center text-[var(--color-text-muted)]">No containers</p>
        ) : (
          <div className={`transition-opacity ${stale ? 'opacity-50' : ''}`}>
            <ServiceTable rows={sorted.map(row)} uptime={uptime24} />
          </div>
        )}
      </DeviceCard>

      {devicesError && <p className="text-sm text-[var(--color-danger)]">{devicesError}</p>}
      {devices.map((d) => (
        <ReportedDevice key={d.id} device={d} uptime={uptime24} now={now} startOpen={devices.length < 4} onChange={loadDevices} onLogs={openDeviceLogs} />
      ))}
      </div>

      {logsFor && <LogsDrawer container={logsFor} onClose={closeLogs} />}
      {deviceApp && <LogsDrawer title={deviceApp.name} fetchText={fetchDeviceLogs} onClose={() => setDeviceApp(null)} />}
    </div>
  );
}
