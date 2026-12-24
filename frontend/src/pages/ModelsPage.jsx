import { useState } from 'preact/hooks';
import { listDevices, modelUsage } from '../api';
import MonitorHeader from '../components/MonitorHeader.jsx';
import Panel from '../components/Panel.jsx';
import { StateLabel } from '../components/Status.jsx';
import Table from '../components/Table.jsx';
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

/** A part of the whole, as a bar and, where there's room, a number. */
function Share({ of }) {
  return (
    <span className="flex items-center gap-3">
      <span className="h-2 flex-1 bg-[var(--color-bg-inset)]">
        <span className="block h-full bg-[var(--color-accent)]" style={{ width: `${100 * of}%` }} />
      </span>
      <span className="hidden w-9 text-right font-mono text-xs sm:inline">{Math.round(100 * of)}%</span>
    </span>
  );
}

/** Each app's numbers and its share of the chosen total, which is the only total shown on phones.
 * Choose an app to see only its trend. */
function ByApp({ usage, price, metrics, chosen, app, onChoose }) {
  const parts = [...usage.apps, ...(usage.other.calls > 0 ? [{ ...usage.other, app: 'everything else' }] : [])]
    .map((a) => ({ ...a, cost: Math.max(0, cost(a, price)) }))
    .sort((a, b) => b[chosen] - a[chosen]);
  if (!parts.length) return null;
  const all = total(parts, chosen);
  const columns = [
    { key: 'app', label: 'App', className: 'sm:w-[20%]' },
    { key: 'share', label: `Share of ${metrics.find((m) => m.key === chosen).label.toLowerCase()}`, className: 'sm:w-[32%]' },
    ...metrics.map((m) => ({ key: m.key, label: m.label, right: true, wide: m.key !== chosen, className: 'w-20 sm:w-[12%]' })),
  ];
  const rows = parts.map((a) => ({
    id: a.app,
    app: a.app,
    share: <Share of={all ? a[chosen] / all : 0} />,
    ...Object.fromEntries(metrics.map((m) => [m.key, m.show(a[m.key])])),
    chosen: a.app === app,
    onClick: a.days && (() => onChoose(a.app === app ? '' : a.app)),
  }));
  return (
    <Panel flush title="By app">
      <Table columns={columns} rows={rows} />
    </Panel>
  );
}

const SERVER_COLUMNS = [
  { key: 'name', label: 'Model' },
  { key: 'device', label: 'Device', wide: true },
  { key: 'state', label: 'State', className: 'w-24 sm:w-auto' },
  { key: 'speed', label: 'Last call', right: true, className: 'w-28 sm:w-auto' },
];

function ModelServers({ devices }) {
  const rows = devices.flatMap((d) =>
    d.models.map((m) => ({
      id: `${d.name}/${m.name}`,
      name: m.name,
      device: d.name,
      state: <StateLabel state={d.online ? m.state : 'unknown'} />,
      speed: m.tokens_per_second != null ? `${Math.round(m.tokens_per_second)} tokens/s` : '—',
    })),
  );
  return rows.length > 0 && (
    <Panel flush title="Model servers">
      <Table columns={SERVER_COLUMNS} rows={rows} />
    </Panel>
  );
}

/** What the home's own models were asked, and what Claude would have charged for it. */
export default function ModelsPage() {
  const [period, setPeriod] = useState(7);
  const [app, setApp] = useState('');
  const [chosen, setChosen] = useState('cost');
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
  const metrics = price && [
    { key: 'cost', label: 'Cost', total: sum('cost'), note: `if run on ${price.name.replace('Claude ', '')}`, show: dollars, least: 0.01 },
    { key: 'calls', label: 'Calls', total: sum('calls'), note: 'answered', show: count, least: 1 },
    { key: 'input', label: 'Input', total: sum('input'), note: `tokens, ${share(sum('cached'), sum('input'))} cached`, show: tokens, least: 1 },
    { key: 'output', label: 'Output', total: sum('output'), note: 'tokens', show: tokens, least: 1 },
  ];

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
            <UsageChart metrics={metrics} days={days} chosen={chosen} onChoose={setChosen} />
            <ByApp usage={usage} price={price} metrics={metrics} chosen={chosen} app={only?.app} onChoose={setApp} />
          </>
        )}
        <ModelServers devices={devices} />
      </div>
    </div>
  );
}
