import { useCallback, useEffect, useState } from 'react';
import { listDevices, modelUsage } from '../api';
import MonitorHeader from '../components/MonitorHeader.jsx';
import Panel from '../components/Panel.jsx';
import { StateDot } from '../components/Status.jsx';
import { day } from '../lib/format';
import { usePoll } from '../lib/usePoll';

const POLL_MS = 60_000;
const PERIODS = [7, 30, 90];

const dollars = (n) => `$${n.toLocaleString('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const tokens = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(n >= 1e8 ? 0 : 1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(0)}K` : `${n}`);
const share = (part, whole) => (whole ? `${Math.round((100 * part) / whole)}%` : '—');
const localDay = (date) => day(`${date}T12:00:00`);

function cost(d, price) {
  return ((d.input - d.cached) * price.input + d.cached * price.cached + d.output * price.output) / 1e6;
}

function Tile({ label, value, note }) {
  return (
    <div className="bp-card flex-1 basis-44 p-4">
      <div className="text-sm text-[var(--color-text-secondary)]">{label}</div>
      <div className="mt-1 text-2xl font-semibold text-[var(--color-text-primary)]">{value}</div>
      <div className="mt-0.5 text-xs text-[var(--color-text-secondary)]">{note}</div>
    </div>
  );
}

/** One column a day; hover or focus one for its numbers. */
function CostChart({ days }) {
  const [at, setAt] = useState(null);
  const max = Math.max(...days.map((d) => d.cost), 0.01);
  const peak = days.findIndex((d) => d.cost === max);
  const every = Math.ceil(days.length / 7);
  const shown = days[at];
  return (
    <div className="min-w-0 flex-[2_1_22rem]">
      <div className="flex min-h-5 justify-between gap-3 text-sm text-[var(--color-text-secondary)]">
        <span>Cost per day</span>
        <span>{shown && `${localDay(shown.date)}: ${dollars(shown.cost)}, ${shown.calls.toLocaleString('en')} calls`}</span>
      </div>
      <div className="mt-6 flex h-36 items-stretch border-b border-[var(--color-border)]" onMouseLeave={() => setAt(null)}>
        {days.map((d, i) => (
          <button
            key={d.date}
            onMouseEnter={() => setAt(i)}
            onFocus={() => setAt(i)}
            onBlur={() => setAt(null)}
            aria-label={`${localDay(d.date)}: ${dollars(d.cost)}, ${d.calls} calls`}
            className="flex min-w-0 flex-1 cursor-default items-end justify-center px-px"
          >
            <span
              className={`relative w-full max-w-6 rounded-t ${at === i ? 'bg-[var(--color-accent-hover)]' : 'bg-[var(--color-accent)]'}`}
              style={{ height: d.cost ? `max(2px, ${(100 * d.cost) / max}%)` : 0 }}
            >
              {i === peak && (
                <span className="absolute bottom-full left-1/2 -translate-x-1/2 pb-1 text-xs text-[var(--color-text-primary)]">{dollars(d.cost)}</span>
              )}
            </span>
          </button>
        ))}
      </div>
      <div className="mt-1.5 flex text-xs text-[var(--color-text-secondary)]">
        {days.map((d, i) => (
          <span key={d.date} className="flex min-w-0 flex-1 justify-center">
            {(days.length - 1 - i) % every === 0 && <span className="whitespace-nowrap">{localDay(d.date)}</span>}
          </span>
        ))}
      </div>
    </div>
  );
}

function DayTable({ days }) {
  const cell = 'px-4 py-2 text-right font-mono text-xs text-[var(--color-text-secondary)]';
  return (
    <Panel flush title="By day" className="mt-4">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[36rem] text-sm">
          <thead className="bg-[var(--color-bg-inset)] text-right text-[var(--color-text-secondary)]">
            <tr>
              {['Day', 'Calls', 'Input', 'Cached', 'Output', 'On Claude'].map((h) => (
                <th key={h} scope="col" className="px-4 py-2 font-medium first:text-left">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--color-border)]">
            {days.map((d) => (
              <tr key={d.date}>
                <th scope="row" className="px-4 py-2 text-left font-normal">
                  {localDay(d.date)}
                </th>
                <td className={cell}>{d.calls.toLocaleString('en')}</td>
                <td className={cell}>{tokens(d.input)}</td>
                <td className={cell}>{share(d.cached, d.input)}</td>
                <td className={cell}>{tokens(d.output)}</td>
                <td className={cell}>{dollars(d.cost)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

/** Each app's part, as the apps report it; the rest is whatever else called the models. */
function AppTable({ apps, days, price }) {
  const total = (rows, key) => rows.reduce((n, r) => n + r[key], 0);
  const rows = apps.map((a) => ({ name: a.app, calls: a.calls, cost: cost(a, price) })).sort((a, b) => b.cost - a.cost);
  const rest = { name: 'Everything else', calls: total(days, 'calls') - total(rows, 'calls'), cost: total(days, 'cost') - total(rows, 'cost') };
  if (rest.calls > 0) rows.push({ ...rest, cost: Math.max(0, rest.cost) });
  return (
    <Panel title="By app" description="Terminal sessions, and calls from before an app began reporting, are under everything else." className="mt-4">
      <ul className="divide-y divide-[var(--color-border)] text-sm">
        {rows.map((r) => (
          <li key={r.name} className="flex items-baseline gap-4 py-2 last:pb-0">
            <span className="min-w-0 flex-1 truncate text-[var(--color-text-primary)]">{r.name}</span>
            <span className="text-xs text-[var(--color-text-secondary)]">{r.calls.toLocaleString('en')} calls</span>
            <span className="w-16 text-right font-mono text-xs text-[var(--color-text-secondary)]">{dollars(r.cost)}</span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function ModelServers({ devices }) {
  const servers = devices.flatMap((d) => d.models.map((m) => ({ ...m, device: d.name, state: d.online ? m.state : 'unknown' })));
  if (!servers.length) return null;
  return (
    <Panel title="Model servers" className="mt-4">
      <ul className="space-y-3">
        {servers.map((m) => (
          <li key={`${m.device}/${m.name}`} className="flex items-center gap-3 text-sm">
            <StateDot state={m.state} />
            <span className="min-w-0 flex-1">
              <span className="block truncate font-mono text-[var(--color-text-primary)]">{m.name}</span>
              <span className="block text-xs text-[var(--color-text-secondary)]">{m.device}</span>
            </span>
            {m.tokens_per_second != null && (
              <span className="text-xs text-[var(--color-text-secondary)]">{Math.round(m.tokens_per_second)} tokens/s, last call</span>
            )}
          </li>
        ))}
      </ul>
    </Panel>
  );
}

/** What the home's own models were asked, and what Claude would have charged for it. */
export default function ModelsPage() {
  const [period, setPeriod] = useState(7);
  const [against, setAgainst] = useState('sonnet');
  const [usage, setUsage] = useState(null);
  const [devices, setDevices] = useState([]);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      const [u, d] = await Promise.all([modelUsage(period), listDevices()]);
      setUsage(u);
      setDevices(d);
      setError('');
    } catch {
      setError('Couldn’t load the models’ numbers.');
    }
  }, [period]);
  usePoll(load, POLL_MS);
  useEffect(() => {
    load();
  }, [load]);

  const price = usage?.prices.find((p) => p.id === against);
  const days = usage?.days.map((d) => ({ ...d, cost: cost(d, price) })) ?? [];
  const busy = days.filter((d) => d.calls);
  const sum = (key) => days.reduce((n, d) => n + d[key], 0);
  const label = 'flex items-center gap-2 whitespace-nowrap text-sm text-[var(--color-text-secondary)]';

  return (
    <div>
      <MonitorHeader />
      <div className="mb-4 flex flex-wrap gap-x-5 gap-y-3">
        <label className={label}>
          Period
          <select className="input" value={period} onChange={(e) => setPeriod(Number(e.target.value))}>
            {PERIODS.map((n) => (
              <option key={n} value={n}>
                Last {n} days
              </option>
            ))}
          </select>
        </label>
        {usage && (
          <label className={label}>
            Compare with
            <select className="input" value={against} onChange={(e) => setAgainst(e.target.value)}>
              {usage.prices.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {error && <p className="mb-4 text-sm text-[var(--color-danger)]">{error}</p>}
      {!usage ? (
        !error && <p className="text-sm text-[var(--color-text-secondary)]">Loading…</p>
      ) : !busy.length ? (
        <Panel>
          <p className="text-sm text-[var(--color-text-secondary)]">No model calls in this period.</p>
        </Panel>
      ) : (
        <>
          <section className="bp-card flex flex-wrap gap-x-10 gap-y-6 p-4">
            <div className="flex-[1_1_14rem]">
              <div className="text-sm text-[var(--color-text-secondary)]">Would have cost</div>
              <div className="my-1 text-5xl font-semibold text-[var(--color-text-primary)]">{dollars(sum('cost'))}</div>
              <div className="text-sm text-[var(--color-text-secondary)]">on {price.name}</div>
              <p className="mt-3 text-xs text-[var(--color-text-secondary)]">
                An estimate at list prices. Claude counts tokens a little differently, and electricity isn’t taken off.
              </p>
            </div>
            <CostChart days={days} />
          </section>
          <div className="mt-4 flex flex-wrap gap-4">
            <Tile label="Calls" value={sum('calls').toLocaleString('en')} note="answered in full" />
            <Tile label="Input tokens" value={tokens(sum('input'))} note={`${share(sum('cached'), sum('input'))} already cached`} />
            <Tile label="Output tokens" value={tokens(sum('output'))} note="written by the models" />
          </div>
          <AppTable apps={usage.apps} days={days} price={price} />
          <DayTable days={[...busy].reverse()} />
        </>
      )}
      <ModelServers devices={devices} />
    </div>
  );
}
