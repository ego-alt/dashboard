import { useState } from 'react';
import { StateDot } from './Status.jsx';

function pctTone(p) {
  if (p == null) return 'slate';
  if (p >= 90) return 'red';
  if (p >= 75) return 'amber';
  return 'slate';
}

function tempTone(t) {
  if (t == null) return 'slate';
  if (t >= 80) return 'red';
  if (t >= 70) return 'amber';
  return 'slate';
}

const BAR_FILL = { slate: 'bg-[var(--color-text-muted)]', amber: 'bg-amber-500', red: 'bg-red-500' };

function Metric({ label, value, percent, tone = 'slate' }) {
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2">
        <dt className="text-xs text-[var(--color-text-muted)]">{label}</dt>
        <dd className="whitespace-nowrap font-mono text-xs text-[var(--color-text-primary)]">{value}</dd>
      </div>
      <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-[var(--color-bg-inset)]">
        <div
          className={`h-full rounded-full ${BAR_FILL[tone]}`}
          style={{ width: `${Math.min(100, Math.max(0, percent || 0))}%` }}
        />
      </div>
    </div>
  );
}

const gb = (mb) => (mb / 1024).toFixed(1);

/** The readings a device sends (or `/stats/system`, for the Pi). */
function Metrics({ m }) {
  const memory = m.memory_total ? (100 * m.memory_used) / m.memory_total : null;
  const disk = m.disk_total ? (100 * m.disk_used) / m.disk_total : null;
  const data = m.data_disk_percent;
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-3 @2xl:grid-cols-4">
      {m.cpu_percent != null && (
        <Metric label="CPU" value={`${Math.round(m.cpu_percent)}%`} percent={m.cpu_percent} tone={pctTone(m.cpu_percent)} />
      )}
      {memory != null && (
        <Metric label="Memory" value={`${gb(m.memory_used)}/${gb(m.memory_total)} GB`} percent={memory} tone={pctTone(memory)} />
      )}
      {disk != null && (
        <Metric label="Disk" value={`${Math.round(m.disk_used)}/${Math.round(m.disk_total)} GB`} percent={disk} tone={pctTone(disk)} />
      )}
      {m.cpu_temp_c != null && (
        <Metric label="CPU temp" value={`${m.cpu_temp_c.toFixed(1)} °C`} percent={(m.cpu_temp_c / 85) * 100} tone={tempTone(m.cpu_temp_c)} />
      )}
      {m.data_mount && (
        <Metric label={`Data ${m.data_mount}`} value={`${m.data_disk_used}/${m.data_disk_total} GB`} percent={data} tone={pctTone(data)} />
      )}
    </dl>
  );
}

/**
 * One device on Monitor: its name, state and readings on a row that opens to
 * show its services. Every device uses it, however it's read.
 */
export default function DeviceCard({ name, state, note, metrics, message, stale = false, startOpen = true, children }) {
  const [open, setOpen] = useState(startOpen);
  return (
    <section className="bp-card mb-4 overflow-hidden">
      <div className="@container px-4 py-3">
        <div className="flex flex-col gap-3 @2xl:flex-row @2xl:items-center @2xl:gap-6">
          <button
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
            className="flex min-h-11 shrink-0 cursor-pointer items-center gap-3 text-left @2xl:w-48"
          >
            <StateDot state={state} />
            <span className="min-w-0 flex-1">
              <span className="block truncate font-semibold text-[var(--color-text-primary)]">{name}</span>
              <span className="block text-xs text-[var(--color-text-secondary)]">{note}</span>
            </span>
            <svg viewBox="0 0 12 12" className={`h-3 w-3 shrink-0 text-[var(--color-text-muted)] ${open ? 'rotate-180' : ''}`} aria-hidden>
              <path d="M2 4l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.5" />
            </svg>
          </button>
          <div className={`min-w-0 flex-1 transition-opacity ${stale ? 'opacity-50' : ''}`}>
            {metrics ? <Metrics m={metrics} /> : <p className="text-sm text-[var(--color-text-secondary)]">{message}</p>}
          </div>
        </div>
      </div>
      {open && <div className="border-t border-[var(--color-border)]">{children}</div>}
    </section>
  );
}
