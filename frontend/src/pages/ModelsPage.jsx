import { Fragment } from 'preact';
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

/** Each app keeps its colour whatever the period. They stay apart to colour-blind eyes too. */
const COLOURS = {
  '大鵰 terminal': '#386ca0',
  '大鵰 chat': '#c49642',
  situation: '#1ba995',
  library: '#af8cd8',
  tapes: '#9e502b',
};
const NEW_APP = '#cfe0f0';
const OTHER = { app: 'other', colour: '#55657a' };

const SERVER_COLUMNS = [
  { key: 'name', label: 'Model' },
  { key: 'device', label: 'Device', wide: true },
  { key: 'state', label: 'State', className: 'w-24 sm:w-auto' },
  { key: 'speed', label: 'Last call', right: true, className: 'w-28 sm:w-auto' },
];

const TOOLS_SHOWN = 10;
const REASONS_SHOWN = 5;
const TOOL_COLUMNS = [
  { key: 'tool', label: 'Tool', className: 'sm:w-[30%]' },
  { key: 'calls', label: 'Calls', right: true, sorts: true, className: 'w-[3.75rem] sm:w-auto' },
  { key: 'failed', label: 'Failed', right: true, sorts: true, className: 'w-16 sm:w-auto' },
  { key: 'refused', label: 'Refused', right: true, className: 'w-[5.25rem] sm:w-auto' },
  { key: 'seconds', label: 'Time', right: true, wide: true },
  { key: 'scheduled', label: 'In jobs', right: true, wide: true },
];

function cost(d, price) {
  return ((d.input - d.cached) * price.input + d.cached * price.cached + d.output * price.output) / 1e6;
}

/** Each app with its days and totals, then `other`: the calls no app reported as its own. */
function byApp({ days, apps }, price) {
  const rest = days.map((d, i) =>
    Object.fromEntries(['calls', 'input', 'cached', 'output'].map((k) => [k, Math.max(0, d[k] - apps.reduce((n, a) => n + a.days[i][k], 0))])),
  );
  return [...apps.map((a) => ({ ...a, colour: COLOURS[a.app.toLowerCase()] || NEW_APP })), { ...OTHER, days: rest }]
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

/** What phones leave out of a tool's row, and why its calls failed. */
function ToolDetail({ time, jobs, reasons }) {
  const why = reasons.slice(0, REASONS_SHOWN).map((r) => [count(r.count), r.reason]);
  const lines = [[time, 'on average', 'sm:hidden'], [jobs, 'in jobs', 'sm:hidden'], ...(why.length ? why : [['—', 'failed']])];
  return (
    <dl className="grid grid-cols-[3.5rem_1fr] gap-x-3 gap-y-1 text-xs text-[var(--color-text-secondary)]">
      {lines.map(([figure, what, only]) => (
        <Fragment key={what}>
          <dt className={`text-right font-mono text-[var(--color-text-primary)] ${only ?? ''}`}>{figure}</dt>
          <dd className={only}>{what}</dd>
        </Fragment>
      ))}
    </dl>
  );
}

/** The tools the apps' models used most in chats, with the calls made in scheduled jobs apart. */
function Tools({ tools }) {
  const [sort, setSort] = useState('calls');
  const number = (n) => (n ? count(n) : '—');
  const seconds = (t) => (t.seconds != null ? `${t.seconds.toFixed(1)} s` : '—');
  const counts = ['calls', 'failed', 'refused', 'scheduled'];
  const sorted = [...tools].sort((a, b) => b[sort] - a[sort]);
  const rest = sorted.slice(TOOLS_SHOWN);
  const others = { tool: `${rest.length} others`, ...Object.fromEntries(counts.map((k) => [k, total(rest, k)])) };
  const rows = [...sorted.slice(0, TOOLS_SHOWN), ...(rest.length ? [others] : [])].map((t) => ({
    id: `${t.app}/${t.tool}`,
    tool: <span className="max-sm:text-xs">{t.tool}</span>,
    seconds: seconds(t),
    detail: t.reasons && <ToolDetail time={seconds(t)} jobs={number(t.scheduled)} reasons={t.reasons} />,
    ...Object.fromEntries(counts.map((k) => [k, number(t[k])])),
  }));
  return rows.length > 0 && (
    <section className="bp-card overflow-hidden">
      <Table columns={TOOL_COLUMNS} rows={rows} sort={sort} onSort={setSort} />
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
            <Tools tools={usage.tools.filter((t) => !only.length || t.app === app)} />
          </>
        )}
        <ModelServers devices={devices} />
      </div>
    </div>
  );
}
