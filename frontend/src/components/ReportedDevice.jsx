import { removeDevice } from '../api';
import { ago, sentence } from '../lib/format';
import { PROBLEM_RANK, STATE } from '../lib/state';
import DeviceCard from './DeviceCard.jsx';
import { StateDot, UptimeStrip } from './Status.jsx';

/** A device that reports itself (device/reporter.py). View only: the
 * dashboard has no way into it. */
export default function ReportedDevice({ device: d, uptime, now, startOpen, onRemoved }) {
  const up = d.services.filter((s) => s.state === 'up').length;
  const worst = [...d.services].sort((a, b) => PROBLEM_RANK[a.state] - PROBLEM_RANK[b.state])[0];
  const heard = d.last_seen ? `Last heard from ${ago(d.last_seen, now)}` : 'Waiting for its first report';

  async function remove() {
    if (!window.confirm(`Remove ${d.name}? Its history goes too, and its key stops working.`)) return;
    try {
      await removeDevice(d.id);
      onRemoved();
    } catch (e) {
      window.alert(sentence(e.body?.detail, `Couldn’t remove ${d.name}.`));
    }
  }

  return (
    <DeviceCard
      name={d.name}
      state={d.online ? (worst?.state ?? 'up') : d.last_seen ? 'down' : 'unknown'}
      note={!d.online ? (d.last_seen ? 'offline' : 'new') : d.services.length ? `${up} of ${d.services.length} up` : 'online'}
      metrics={d.online ? d.metrics : null}
      message={heard}
      startOpen={startOpen || !d.online || (worst && worst.state !== 'up')}
    >
      <ul className="divide-y divide-[var(--color-border)] border-b border-[var(--color-border)] empty:hidden">
        {d.services.map((s) => {
          const state = d.online ? s.state : 'unknown';
          return (
            <li key={s.name} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2.5 text-sm">
              <span className="w-32 truncate font-mono text-[var(--color-text-primary)]">{s.name}</span>
              <span className={`flex w-24 items-center gap-1.5 text-xs ${STATE[state].text}`}>
                <StateDot state={state} />
                {STATE[state].label}
              </span>
              <UptimeStrip data={uptime} name={`${d.name}/${s.name}`} className="w-full sm:w-64" />
            </li>
          );
        })}
      </ul>
      <div className="flex items-center justify-between gap-4 px-4 py-2.5 text-xs text-[var(--color-text-secondary)]">
        <span>{d.online && heard}</span>
        <button onClick={remove} className="btn-link btn-link-danger">
          Remove device
        </button>
      </div>
    </DeviceCard>
  );
}
