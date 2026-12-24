import { useState } from 'preact/hooks';
import { deviceAction, removeDevice } from '../api';
import { age, ago, secondsSince, sentence } from '../lib/format';
import { PROBLEM_RANK, STATE } from '../lib/state';
import DeviceCard from './DeviceCard.jsx';
import { StateDot, UptimeStrip } from './Status.jsx';

/** A device that reports itself (device/reporter.py), and does what its apps'
 * homestack.toml allow when asked. */
export default function ReportedDevice({ device: d, uptime, now, startOpen, onChange, onLogs }) {
  const [restarting, setRestarting] = useState('');
  const [notice, setNotice] = useState('');
  const up = d.services.filter((s) => s.state === 'up').length;
  const worst = [...d.services].sort((a, b) => PROBLEM_RANK[a.state] - PROBLEM_RANK[b.state])[0];
  const heard = d.last_seen ? `Last heard from ${ago(d.last_seen, now)}` : 'Waiting for its first report';

  async function restart(s) {
    if (!window.confirm(`Restart ${s.name}? It will be unavailable for a few seconds.`)) return;
    setRestarting(s.name);
    setNotice('');
    try {
      await deviceAction(d.id, s.name, 'restart');
      setNotice(`${s.name} restarted.`);
    } catch (e) {
      setNotice(`Couldn’t restart ${s.name}: ${sentence(e.body?.detail, 'no response')}`);
    } finally {
      setRestarting('');
      onChange();
    }
  }

  async function remove() {
    if (!window.confirm(`Remove ${d.name}? Its history goes too, and its key stops working.`)) return;
    try {
      await removeDevice(d.id);
      onChange();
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
      {notice && <p className="px-4 pt-3 text-sm text-[var(--color-text-secondary)]" aria-live="polite">{notice}</p>}
      <ul className="divide-y divide-[var(--color-border)] border-b border-[var(--color-border)] empty:hidden">
        {d.services.map((s) => {
          const state = d.online ? s.state : 'unknown';
          return (
            <li key={s.name} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2.5 text-sm">
              <span className="min-w-0 flex-1 truncate font-mono lowercase sm:w-32 sm:flex-none text-[var(--color-text-primary)]">{s.name}</span>
              <span className={`flex items-center gap-1.5 text-xs sm:w-24 ${STATE[state].text}`}>
                <StateDot state={state} />
                {restarting === s.name ? 'restarting…' : STATE[state].label}
              </span>
              <span className="whitespace-nowrap text-xs sm:w-20 text-[var(--color-text-secondary)]">
                {d.online && s.since && `up ${age(secondsSince(s.since, now))}`}
              </span>
              <UptimeStrip data={uptime} name={`${d.name}/${s.name}`} className="w-full sm:w-64" />
              {d.online && (
                <span className="ml-auto flex items-center gap-3 text-xs sm:text-sm">
                  {s.actions.includes('logs') && <button className="btn-link text-xs" onClick={() => onLogs(d, s)}>Logs</button>}
                  {s.actions.includes('restart') && (
                    <button className="btn-link text-xs" disabled={!!restarting} onClick={() => restart(s)}>Restart</button>
                  )}
                </span>
              )}
            </li>
          );
        })}
      </ul>
      <div className="flex items-center justify-between gap-4 px-4 py-2.5 text-xs text-[var(--color-text-secondary)]">
        <span>{[d.online && heard, d.backed_up && `data backed up ${ago(d.backed_up, now)}`].filter(Boolean).join(' · ')}</span>
        <button onClick={remove} className="btn-link btn-link-danger">
          Remove
        </button>
      </div>
    </DeviceCard>
  );
}
