import { useState } from 'preact/hooks';
import { listDevices, modelUsage } from '../api';
import Loading from '../components/Loading.jsx';
import MonitorHeader from '../components/MonitorHeader.jsx';
import Panel from '../components/Panel.jsx';
import Problem from '../components/Problem.jsx';
import { StateDot } from '../components/Status.jsx';
import { clock, day } from '../lib/format';
import { usePoll } from '../lib/usePoll';

const POLL_MS = 60_000;
const PERIODS = [7, 30, 90];

const dollars = (n) => `$${n.toLocaleString('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const tokens = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(n >= 1e8 ? 0 : 1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(0)}K` : `${n}`);
const count = (n) => n.toLocaleString('en');
const share = (part, whole) => (whole ? `${Math.round((100 * part) / whole)}%` : '—');
const total = (rows, key) => rows.reduce((n, r) => n + r[key], 0);
const localDay = (date) => day(`${date}T12:00:00`);

function cost(d, price) {
  return ((d.input - d.cached) * price.input + d.cached * price.cached + d.output * price.output) / 1e6;
}

/** A small square on phones, so the three sit side by side. */
function Tile({ label, value, note }) {
  return (
    <div className="bp-card flex aspect-square min-w-0 flex-col justify-center p-2 sm:aspect-auto sm:p-4">
      <dt className="text-xs text-[var(--color-text-muted)] sm:text-sm">{label}</dt>
      <dd className="mt-1 text-lg font-semibold text-[var(--color-text-primary)]">{value}</dd>
      <dd className="whitespace-nowrap text-xs text-[var(--color-text-muted)]">{note}</dd>
    </div>
  );
}

/** One column a day; point at one or tap it for its numbers. */
function CostChart({ days }) {
  const [at, setAt] = useState(null);
  const max = Math.max(...days.map((d) => d.cost), 0.01);
  const peak = days.findIndex((d) => d.cost === max);
  const every = Math.ceil(days.length / 7);
  const shown = days[at];
  return (
    <div className="min-w-0 flex-[2_1_22rem]">
      <div className="flex min-h-5 justify-between gap-3 text-sm text-[var(--color-text-muted)]">
        <span>Cost per day</span>
        <span>{shown && `${localDay(shown.date)}: ${dollars(shown.cost)}, ${count(shown.calls)} calls`}</span>
      </div>
      <div className="mt-6 flex h-36 items-stretch border-b border-[var(--color-border)]" onMouseLeave={() => setAt(null)}>
        {days.map((d, i) => (
          <button
            key={d.date}
            onMouseEnter={() => setAt(i)}
            onClick={() => setAt(i)}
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
      <div className="mt-2 flex text-xs text-[var(--color-text-muted)]">
        {days.map((d, i) => (
          <span key={d.date} className="flex min-w-0 flex-1 justify-center">
            {(days.length - 1 - i) % every === 0 && <span className={`whitespace-nowrap ${((days.length - 1 - i) / every) % 2 ? 'max-sm:hidden' : ''}`}>{localDay(d.date)}</span>}
          </span>
        ))}
      </div>
    </div>
  );
}

/** Rows of a name and its numbers. */
function Table({ head, rows }) {
  return (
    <table className="w-full text-sm">
      <thead className="bg-[var(--color-bg-inset)] text-right text-[var(--color-text-muted)]">
        <tr>
          {head.map((h) => (
            <th key={h} scope="col" className="px-2 py-2 font-medium first:pl-4 first:text-left last:pr-4 sm:px-3">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody className="divide-y divide-[var(--color-border)]">
        {rows.map(([name, ...numbers]) => (
          <tr key={name} className="hover:bg-[var(--color-highlight-soft)]">
            <th scope="row" className="py-2 pl-4 pr-2 text-left font-normal text-[var(--color-text-primary)]">
              {name}
            </th>
            {numbers.map((n, i) => (
              <td key={head[i + 1]} className="whitespace-nowrap px-2 py-2 text-right text-xs text-[var(--color-text-secondary)] last:pr-4 sm:px-3">
                {n}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Each app's part, as the apps report it, then whatever else called the models. */
function appRows({ apps, other }, price) {
  const row = (name, a) => [name, count(a.calls), dollars(Math.max(0, cost(a, price)))];
  const rows = [...apps].sort((a, b) => cost(b, price) - cost(a, price)).map((a) => row(a.app, a));
  return other.calls > 0 ? [...rows, row('Everything else', other)] : rows;
}

function ModelServers({ devices }) {
  const servers = devices.flatMap((d) => d.models.map((m) => ({ ...m, device: d.name, state: d.online ? m.state : 'unknown' })));
  if (!servers.length) return null;
  return (
    <Panel flush title="Model servers" className="mt-4">
      <ul className="divide-y divide-[var(--color-border)]">
        {servers.map((m) => (
          <li key={`${m.device}/${m.name}`} className="flex items-center gap-3 px-4 py-3 text-sm">
            <StateDot state={m.state} />
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[var(--color-text-primary)]">{m.name}</span>
              <span className="block text-xs text-[var(--color-text-muted)]">{m.device}</span>
            </span>
            {m.tokens_per_second != null && (
              <span className="text-xs text-[var(--color-text-muted)]">{Math.round(m.tokens_per_second)} tokens/s, last call</span>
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

  async function load(days = period) {
    try {
      const [u, d] = await Promise.all([modelUsage(days), listDevices()]);
      setUsage(u);
      setDevices(d);
      setError('');
    } catch {
      setError('Couldn’t load the models’ numbers.');
    }
  }
  usePoll(load, POLL_MS);

  function choose(days) {
    setPeriod(days);
    load(days);
  }

  const price = usage?.prices.find((p) => p.id === against);
  const days = usage?.days.map((d) => ({ ...d, cost: cost(d, price) })) ?? [];
  const busy = days.filter((d) => d.calls);
  const sum = (key) => total(days, key);

  return (
    <div>
      <MonitorHeader />
      <div className="mb-4 flex gap-3 sm:w-80">
        <select className="input" aria-label="Period" value={period} onInput={(e) => choose(Number(e.target.value))}>
          {PERIODS.map((n) => (
            <option key={n} value={n}>
              Last {n} days
            </option>
          ))}
        </select>
        {usage && (
          <select className="input" aria-label="Compare with" value={against} onInput={(e) => setAgainst(e.target.value)}>
            {usage.prices.map((p) => (
              <option key={p.id} value={p.id}>
                vs {p.name.replace('Claude ', '')}
              </option>
            ))}
          </select>
        )}
      </div>
      {error && <Problem onRetry={() => load()} className="mb-4">{error}</Problem>}
      {!usage ? (
        !error && <Loading rows={5} className="bp-card px-4" />
      ) : !busy.length ? (
        <Panel>
          <p className="text-sm text-[var(--color-text-muted)]">No model calls in this period.</p>
        </Panel>
      ) : (
        <>
          <Panel title="Would have cost" description={`On ${price.name} at list prices, roughly: Claude counts tokens a little differently.`}>
            <div className="flex flex-wrap gap-x-8 gap-y-4">
              <div className="flex-[1_1_10rem] text-3xl font-semibold text-[var(--color-text-primary)]">{dollars(sum('cost'))}</div>
              <CostChart days={days} />
            </div>
          </Panel>
          <dl className="mt-4 grid grid-cols-3 gap-3 sm:gap-4">
            <Tile label="Calls" value={count(sum('calls'))} note="answered" />
            <Tile label="Tokens in" value={tokens(sum('input'))} note={`${share(sum('cached'), sum('input'))} cached`} />
            <Tile label="Tokens out" value={tokens(sum('output'))} note="written" />
          </dl>
          <div className="mt-4 grid gap-4 lg:grid-cols-2 lg:items-start">
            {(usage.apps.length > 0 || usage.other.calls > 0) && (
              <Panel flush title="By app" description={usage.since && `Since ${clock(usage.since)}, when apps began saying who they are.`}>
                <Table head={['App', 'Calls', 'Cost']} rows={appRows(usage, price)} />
              </Panel>
            )}
            <Panel flush title="By day">
              <Table
                head={['Day', 'Calls', 'Input', 'Cached', 'Output']}
                rows={[...busy].reverse().map((d) => [localDay(d.date), count(d.calls), tokens(d.input), share(d.cached, d.input), tokens(d.output)])}
              />
            </Panel>
          </div>
        </>
      )}
      <ModelServers devices={devices} />
    </div>
  );
}
