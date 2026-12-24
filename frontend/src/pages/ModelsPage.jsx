import { useState } from 'preact/hooks';
import { listDevices, modelUsage } from '../api';
import MonitorHeader from '../components/MonitorHeader.jsx';
import Panel from '../components/Panel.jsx';
import { StateDot } from '../components/Status.jsx';
import UsageChart from '../components/UsageChart.jsx';
import { day } from '../lib/format';
import { usePoll } from '../lib/usePoll';

const POLL_MS = 60_000;
const PERIODS = [7, 30, 90];

const dollars = (n) => `$${n.toLocaleString('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const tokens = new Intl.NumberFormat('en', { notation: 'compact', maximumSignificantDigits: 3 }).format;
const count = (n) => n.toLocaleString('en');
const share = (part, whole) => (whole ? `${Math.round((100 * part) / whole)}%` : '—');
const total = (rows, key) => rows.reduce((n, r) => n + r[key], 0);
const localDay = (date) => day(`${date}T12:00:00`);

function cost(d, price) {
  return ((d.input - d.cached) * price.input + d.cached * price.cached + d.output * price.output) / 1e6;
}

/** Rows of a name and its numbers. */
function Table({ head, rows }) {
  return (
    <table className="w-full text-sm sm:table-fixed">
      <thead className="bg-[var(--color-bg-inset)] text-right text-[var(--color-text-muted)]">
        <tr>
          {head.map((h) => (
            <th key={h} scope="col" className="px-2 py-2 font-medium sm:first:w-2/5 first:pl-4 first:text-left last:pr-4 sm:px-3">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody className="divide-y divide-[var(--color-border)]">
        {rows.map(([name, ...numbers]) => (
          <tr key={name} className="hover:bg-[var(--color-highlight-soft)]">
            <th scope="row" className="py-2 pl-4 pr-2 text-left font-mono font-normal lowercase text-[var(--color-text-primary)]">
              {name}
            </th>
            {numbers.map((n, i) => (
              <td key={head[i + 1]} className="whitespace-nowrap px-2 py-2 text-right font-mono text-xs text-[var(--color-text-secondary)] last:pr-4 sm:px-3">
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
  const row = (name, a) => [name, count(a.calls), tokens(a.input), tokens(a.output), dollars(Math.max(0, cost(a, price)))];
  const rows = [...apps].sort((a, b) => cost(b, price) - cost(a, price)).map((a) => row(a.app, a));
  return other.calls > 0 ? [...rows, row('everything else', other)] : rows;
}

function ModelServers({ devices }) {
  const servers = devices.flatMap((d) => d.models.map((m) => ({ ...m, device: d.name, state: d.online ? m.state : 'unknown' })));
  if (!servers.length) return null;
  return (
    <Panel flush title="Model servers">
      <ul className="divide-y divide-[var(--color-border)]">
        {servers.map((m) => (
          <li key={`${m.device}/${m.name}`} className="flex items-center gap-3 px-4 py-2.5 text-sm">
            <StateDot state={m.state} />
            <span className="min-w-0 flex-1">
              <span className="block truncate font-mono text-[var(--color-text-primary)]">{m.name}</span>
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
  const [app, setApp] = useState('');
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
  const only = usage?.apps.find((a) => a.app === app);
  const days = (only ?? usage)?.days.map((d) => ({ ...d, label: localDay(d.date), cost: cost(d, price) })) ?? [];
  const sum = (key) => total(days, key);

  return (
    <div>
      <MonitorHeader />
      <div className="mb-4 grid grid-cols-2 gap-3 sm:w-[30rem] sm:grid-cols-3">
        <select className="input" aria-label="Period" value={period} onInput={(e) => choose(Number(e.target.value))}>
          {PERIODS.map((n) => (
            <option key={n} value={n}>
              Last {n} days
            </option>
          ))}
        </select>
        {usage && (
          <>
            <select className="input" aria-label="App" value={only?.app ?? ''} onInput={(e) => setApp(e.target.value)}>
              <option value="">All apps</option>
              {usage.apps.map((a) => (
                <option key={a.app} value={a.app}>
                  {a.app.toLowerCase()}
                </option>
              ))}
            </select>
            <select className="input col-span-2 sm:col-span-1" aria-label="Compare with" value={against} onInput={(e) => setAgainst(e.target.value)}>
              {usage.prices.map((p) => (
                <option key={p.id} value={p.id}>
                  vs {p.name.replace('Claude ', '')}
                </option>
              ))}
            </select>
          </>
        )}
      </div>
      <div className="space-y-6">
        {error && <p className="text-sm text-[var(--color-danger)]">{error}</p>}
        {!usage ? (
          !error && <p className="text-sm text-[var(--color-text-muted)]">Loading…</p>
        ) : !sum('calls') ? (
          <Panel>
            <p className="text-sm text-[var(--color-text-muted)]">No model calls in this period.</p>
          </Panel>
        ) : (
          <>
            <UsageChart
              days={days}
              metrics={[
                { key: 'cost', label: 'Cost', total: sum('cost'), note: `if run on ${price.name.replace('Claude ', '')}`, show: dollars, least: 0.01 },
                { key: 'calls', label: 'Calls', total: sum('calls'), note: 'answered', show: count, least: 1 },
                { key: 'input', label: 'Input', total: sum('input'), note: `tokens, ${share(sum('cached'), sum('input'))} cached`, show: tokens, least: 1 },
                { key: 'output', label: 'Output', total: sum('output'), note: 'tokens', show: tokens, least: 1 },
              ]}
            />
            {!only && (usage.apps.length > 0 || usage.other.calls > 0) && (
              <Panel flush title="By app">
                <Table head={['App', 'Calls', 'Input', 'Output', 'Cost']} rows={appRows(usage, price)} />
              </Panel>
            )}
          </>
        )}
        <ModelServers devices={devices} />
      </div>
    </div>
  );
}
