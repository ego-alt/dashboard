import { day, pct, time } from '../lib/format';
import { STATE } from '../lib/state';

export function StateDot({ state, className = '' }) {
  const s = STATE[state] || STATE.unknown;
  return <span className={`inline-block h-2 w-2 shrink-0 rounded-full ${s.dot} ${className}`} />;
}

function bucketTone(b) {
  if (!b) return null;
  const [, degraded, down] = b;
  if (down > 0) return 'bg-[var(--color-danger)]';
  if (degraded > 0) return 'bg-[var(--color-warn)]';
  return 'bg-[var(--color-text-muted)]';
}

function bucketTitle(b, label) {
  if (!b) return `${label}: no data`;
  const [up, degraded, down] = b;
  const parts = [`${up} min up`];
  if (degraded) parts.push(`${degraded} min not answering`);
  if (down) parts.push(`${down} min down`);
  return `${label}: ${parts.join(', ')}`;
}

function bucketLabel(start, kind, i) {
  const t = new Date(Date.parse(start) + i * (kind === 'hour' ? 3600e3 : 86400e3));
  return kind === 'hour' ? time(t) : day(t, { weekday: true });
}

/**
 * A row of thin ticks, one per hour or day, oldest on the left: filled when up,
 * amber for any minutes without an answer, red for any downtime, hollow with no data.
 * `showSpan` says how long it covers, where no heading does.
 */
export function UptimeStrip({ data, name, showPct = true, showSpan = true, className = '' }) {
  const entry = data?.services?.[name];
  const n = data?.bucket === 'hour' ? 24 : (entry?.buckets.length ?? 30);
  const buckets = entry?.buckets ?? Array(n).fill(null);
  const span = data?.bucket === 'hour' ? '24 h' : `${buckets.length} days`;
  return (
    <div className={`flex items-center gap-2 ${className}`}>
      <div className="flex h-3 flex-1 items-stretch gap-px" aria-label={`Uptime over ${span}: ${pct(entry?.pct)}`}>
        {buckets.map((b, i) => {
          const tone = bucketTone(b);
          return (
            <span
              key={i}
              title={data ? bucketTitle(b, bucketLabel(data.start, data.bucket, i)) : undefined}
              className={`min-w-[2px] flex-1 rounded-[1px] ${
                tone ?? 'border border-[var(--color-border)]'
              } ${tone && tone.includes('muted') ? 'opacity-60' : ''}`}
            />
          );
        })}
      </div>
      {showPct && (
        <span className={`shrink-0 whitespace-nowrap text-right text-xs text-[var(--color-text-muted)] ${showSpan ? 'min-w-28' : 'w-16'}`}>
          {pct(entry?.pct)}
          {showSpan && ` in ${span}`}
        </span>
      )}
    </div>
  );
}
