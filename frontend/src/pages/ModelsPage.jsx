import { useState } from 'preact/hooks';
import { listDevices, modelUsage } from '../api';
import MonitorHeader from '../components/MonitorHeader.jsx';
import Panel from '../components/Panel.jsx';
import Readings from '../components/Readings.jsx';
import StackedBars, { Swatch } from '../components/StackedBars.jsx';
import { StateLabel } from '../components/Status.jsx';
import Table from '../components/Table.jsx';
import { day } from '../lib/format';
import { usePoll } from '../lib/usePoll';

const POLL_MS = 60_000;
const PERIODS = [7, 30, 90];

const dollars = (n) => `$${n.toLocaleString('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumSignificantDigits: 3 }).format;
const count = (n) => n.toLocaleString('en');
const total = (rows, key) => rows.reduce((n, r) => n + r[key], 0);

const METRICS = [
  { key: 'cost', label: 'Cost', unit: 'USD', show: dollars, least: 0.01 },
  { key: 'calls', label: 'Calls', unit: 'calls', show: count, least: 1 },
  { key: 'input', label: 'Input', unit: 'tokens', show: compact, least: 1 },
  { key: 'output', label: 'Output', unit: 'tokens', show: compact, least: 1 },
];

/** Steps of the accent, light and dark in turn so neighbours stand apart. */
const COLOURS = ['#5f8fbd', '#cfe0f0', '#3f6890', '#9fbedc', '#4f7ca8', '#e4edf6'];
const OTHER = { app: 'other', colour: '#55657a' };

const SERVER_COLUMNS = [
  { key: 'name', label: 'Model' },
  { key: 'device', label: 'Device', wide: true },
  { key: 'state', label: 'State', className: 'w-24 sm:w-auto' },
  { key: 'speed', label: 'Last call', right: true, className: 'w-28 sm:w-auto' },
];

function cost(d, price) {
  return ((d.input - d.cached) * price.input + d.cached * price.cached + d.output * price.output) / 1e6;
}

/** Each app with its days and totals, then `other`: the calls no app reported as its own. */
function byApp({ days, apps }, price) {
  const names = apps.map((a) => a.app).sort();
  const rest = days.map((d, i) =>
    Object.fromEntries(['calls', 'input', 'cached', 'output'].map((k) => [k, Math.max(0, d[k] - apps.reduce((n, a) => n + a.days[i][k], 0))])),
  );
  return [...apps.map((a) => ({ ...a, colour: COLOURS[names.indexOf(a.app) % COLOURS.length] })), { ...OTHER, days: rest }]
    .map((a) => {
      const priced = a.days.map((d) => ({ ...d, cost: cost(d, price) }));
      return { ...a, days: priced, ...Object.fromEntries(METRICS.map((m) => [m.key, total(priced, m.key)])) };
    })
    .filter((a) => a.calls > 0);
}

function Select({ label, value, options, onChoose }) {
  return (
    <select className="input" aria-label={label} value={value} onInput={(e) => onChoose(e.target.value)}>
      {options.map(([v, text]) => (
        <option key={v} value={v}>{text}</option>
      ))}
    </select>
  );
}

/** The totals, the chart and the table of one selection. */
function Usage({ days, apps, metric }) {
  const all = total(apps, metric.key);
  const shown = [...apps].sort((a, b) => (a.app === OTHER.app) - (b.app === OTHER.app) || b[metric.key] - a[metric.key]);
  const row = (a, name) => ({
    id: a.app, app: name, share: all ? `${((100 * a[metric.key]) / all).toFixed(1)}%` : '—',
    ...Object.fromEntries(METRICS.map((m) => [m.key, m.show(a[m.key])])),
  });
  const sums = Object.fromEntries(METRICS.map((m) => [m.key, total(apps, m.key)]));
  const columns = [
    { key: 'app', label: 'App', className: 'sm:w-[30%]' },
    { key: 'share', label: 'Share', right: true, className: 'w-20 sm:w-auto' },
    ...METRICS.map((m) => ({ key: m.key, label: m.label, right: true, wide: m.key !== metric.key, className: 'w-24 max-sm:pr-4 sm:w-auto' })),
  ];
  return (
    <section className="bp-card overflow-hidden">
      <Readings items={METRICS.map((m) => [m.label, m.show(sums[m.key])])} />
      <StackedBars
        days={days}
        series={shown.map((a) => ({ name: a.app, colour: a.colour, values: a.days.map((d) => d[metric.key]) }))}
        unit={metric.unit}
        show={metric.show}
        least={metric.least}
      />
      <div className="border-t border-[var(--color-border)]">
        <Table
          columns={columns}
          rows={[...shown.map((a) => row(a, <><Swatch colour={a.colour} />{a.app}</>)), ...(shown.length > 1 ? [row({ ...sums, app: 'total' }, 'total')] : [])]}
        />
      </div>
    </section>
  );
}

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
    <section className="bp-card overflow-hidden">
      <Table columns={SERVER_COLUMNS} rows={rows} />
    </section>
  );
}

/** What the home's own models were asked, and what Claude would have charged for it. */
export default function ModelsPage() {
  const [period, setPeriod] = useState(PERIODS[0]);
  const [metric, setMetric] = useState('cost');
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
    setPeriod(Number(days));
    load(Number(days));
  }

  const apps = usage ? byApp(usage, usage.prices.find((p) => p.id === against)) : [];
  const only = apps.filter((a) => a.app === app);

  return (
    <div>
      <MonitorHeader />
      <div className="space-y-6">
        {error && <p className="text-sm text-[var(--color-danger)]">{error}</p>}
        {!usage ? (
          !error && <p className="text-sm text-[var(--color-text-muted)]">Loading…</p>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <Select label="Period" value={period} onChoose={choose} options={PERIODS.map((n) => [n, `Last ${n} days`])} />
              <Select label="Metric" value={metric} onChoose={setMetric} options={METRICS.map((m) => [m.key, m.label])} />
              <Select label="App" value={only.length ? app : ''} onChoose={setApp} options={[['', 'All apps'], ...apps.map((a) => [a.app, a.app.toLowerCase()])]} />
              <Select label="Prices" value={against} onChoose={setAgainst} options={usage.prices.map((p) => [p.id, `${p.name.replace('Claude ', '')} prices`])} />
            </div>
            {apps.length ? (
              <Usage days={usage.days.map((d) => day(`${d.date}T12:00:00`))} apps={only.length ? only : apps} metric={METRICS.find((m) => m.key === metric)} />
            ) : (
              <Panel>
                <p className="text-sm text-[var(--color-text-muted)]">No model calls in this period.</p>
              </Panel>
            )}
          </>
        )}
        <ModelServers devices={devices} />
      </div>
    </div>
  );
}
