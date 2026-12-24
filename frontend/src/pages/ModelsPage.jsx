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

/** Each app's part of the chosen total, then whatever else called the models. Choose an app to see only its trend. */
function ByApp({ usage, price, metric, app, onChoose }) {
  const parts = usage.other.calls > 0 ? [...usage.apps, { ...usage.other, app: 'everything else' }] : usage.apps;
  if (!parts.length) return null;
  const value = (a) => Math.max(0, metric.key === 'cost' ? cost(a, price) : a[metric.key]);
  const max = Math.max(...parts.map(value));
  const all = parts.reduce((n, a) => n + value(a), 0);
  return (
    <Panel title={`${metric.label} by app`}>
      <ul className="-mx-2">
        {[...parts].sort((a, b) => value(b) - value(a)).map((a) => (
          <li key={a.app}>
            <button
              onClick={() => onChoose(a.app === app ? '' : a.app)}
              disabled={!a.days}
              aria-pressed={a.app === app}
              className={`grid w-full grid-cols-[6rem_1fr_4rem_2.5rem] items-center gap-3 rounded px-2 py-1.5 text-left text-sm sm:grid-cols-[9rem_1fr_5rem_3rem] ${
                a.app === app ? 'bg-[var(--color-highlight-soft)]' : ''
              } ${a.days ? 'cursor-pointer hover:bg-[var(--color-highlight-soft)]' : ''} ${app && a.app !== app ? 'opacity-50' : ''}`}
            >
              <span className="truncate font-mono lowercase text-[var(--color-text-primary)]">{a.app}</span>
              <span className="h-3 rounded-r bg-[var(--color-accent)]" style={{ width: value(a) ? `max(2px, ${(100 * value(a)) / max}%)` : 0 }} />
              <span className="text-right tabular-nums text-[var(--color-text-primary)]">{metric.show(value(a))}</span>
              <span className="text-right text-xs tabular-nums text-[var(--color-text-muted)]">{share(value(a), all)}</span>
            </button>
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
            <ByApp usage={usage} price={price} metric={metrics.find((m) => m.key === chosen)} app={only?.app} onChoose={setApp} />
          </>
        )}
        <ModelServers devices={devices} />
      </div>
    </div>
  );
}
