import { STATE } from '../lib/state';
import { StateDot, UptimeStrip } from './Status.jsx';

const CELL = 'whitespace-nowrap px-3 py-2';
const HEAD = `${CELL} font-medium`;
const NUMBER = 'text-right font-mono text-xs text-[var(--color-text-secondary)]';

function Name({ s }) {
  const tone = `font-mono text-sm lowercase ${s.minor ? 'text-[var(--color-text-muted)]' : 'text-[var(--color-text-primary)]'}`;
  return s.onLogs ? (
    <button onClick={s.onLogs} className={`max-w-full truncate hover:underline ${tone}`} title="Show logs">{s.title}</button>
  ) : (
    <span className={`truncate ${tone}`}>{s.title}</span>
  );
}

function State({ s }) {
  if (s.pending) return <span className="text-xs text-[var(--color-text-secondary)]">{s.pending}</span>;
  const { text, label } = STATE[s.state] || STATE.unknown;
  return (
    <span className={`flex items-center gap-1.5 text-xs ${text}`} title={s.detail}>
      <StateDot state={s.state} />
      {label}
    </span>
  );
}

function Restarts({ n }) {
  return n > 0 && <span className="ml-2 text-xs text-[var(--color-text-muted)]" title={`Restarted ${n} times by Docker`}>↻{n}</span>;
}

/** What can be done to one of them: `[label, act, disabled]` each. */
function Actions({ s }) {
  return (
    <span className="flex items-center justify-end gap-3">
      {s.onLogs && <button className="btn-link text-xs" onClick={s.onLogs}>Logs</button>}
      {s.actions.map(([label, act, disabled]) => (
        <button key={label} className="btn-link text-xs" onClick={act} disabled={disabled}>{label}</button>
      ))}
    </span>
  );
}

/**
 * What runs on a device, the same on every device: a table whose columns line up
 * from one card to the next, or a card each where it's narrow (by the card's
 * width, not the screen's, so it also switches beside the logs pane).
 */
export default function ServiceTable({ rows, uptime }) {
  return (
    <div className="@container">
      <table className="hidden w-full table-fixed text-sm @4xl:table">
        <thead className="bg-[var(--color-bg-inset)] text-left text-[var(--color-text-muted)]">
          <tr>
            <th className={`${HEAD} pl-4`}>Name</th>
            <th className={`${HEAD} w-24`}>State</th>
            <th className={`${HEAD} w-28`}>Uptime</th>
            <th className={`${HEAD} w-44`}>Last 24 h</th>
            <th className={`${HEAD} w-20 text-right`}>CPU</th>
            <th className={`${HEAD} w-32 text-right`}>Memory</th>
            <th className="w-44"></th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[var(--color-border)]">
          {rows.map((s) => (
            <tr key={s.name} className="hover:bg-[var(--color-highlight-soft)]">
              <td className={`${CELL} pl-4`}><Name s={s} /></td>
              <td className={CELL}><State s={s} /></td>
              <td className={`${CELL} text-[var(--color-text-secondary)]`}>{s.uptime}<Restarts n={s.restarts} /></td>
              <td className={CELL}><UptimeStrip data={uptime} name={s.name} /></td>
              <td className={`${CELL} ${NUMBER}`}>{s.cpu || '—'}</td>
              <td className={`${CELL} ${NUMBER}`}>{s.memory || '—'}</td>
              <td className={`${CELL} pr-4`}><Actions s={s} /></td>
            </tr>
          ))}
        </tbody>
      </table>

      <ul className="divide-y divide-[var(--color-border)] @4xl:hidden">
        {rows.map((s) => (
          <li key={s.name} className="space-y-2 px-4 py-3">
            <div className="flex items-center gap-3">
              <Name s={s} />
              <State s={s} />
              <span className="ml-auto whitespace-nowrap text-xs text-[var(--color-text-muted)]">{s.uptime}<Restarts n={s.restarts} /></span>
            </div>
            <UptimeStrip data={uptime} name={s.name} />
            <div className="flex items-center gap-3 font-mono text-xs text-[var(--color-text-secondary)]">
              {s.memory && <span>{s.cpu || '—'} · {s.memory}</span>}
              <span className="ml-auto font-sans"><Actions s={s} /></span>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}
