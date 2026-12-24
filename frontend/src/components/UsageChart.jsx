import { useState } from 'preact/hooks';

/** Round steps (1, 2 or 5 times a power of ten, `least` or more) from zero to `max` or just over. */
function scale(max, least) {
  const rough = (max || 1) / 4;
  const ten = 10 ** Math.floor(Math.log10(rough));
  const step = Math.max(least, ten * [1, 2, 5, 10].find((n) => n * ten >= rough));
  return Array.from({ length: Math.max(1, Math.ceil((max || 1) / step - 1e-9)) + 1 }, (_, i) => i * step);
}

/** A reading that chooses what's drawn: marked like the page you're on in the top bar. */
function Reading({ label, value, on, onClick }) {
  return (
    <button onClick={onClick} aria-pressed={on} className={`bp-nav-link cursor-pointer text-left sm:flex sm:items-baseline sm:gap-2 ${on ? 'bp-nav-link-active' : ''}`}>
      <span className="block text-xs">{label}</span>
      <span className="block font-mono text-xs text-[var(--color-text-primary)]">{value}</span>
    </button>
  );
}

/**
 * Totals for the period, one of them drawn day by day: choose a total to see its
 * trend (`chosen`, a metric's key). A day's column shows all its numbers when it's hovered, tapped or focused.
 * `metrics` are `{ key, label, total, show, least }`, `days` are
 * `{ label, [key]: number }`.
 */
export default function UsageChart({ metrics, days, chosen, onChoose }) {
  const [at, setAt] = useState(null);
  const metric = metrics.find((m) => m.key === chosen);
  const ticks = scale(Math.max(...days.map((d) => d[chosen])), metric.least);
  const top = ticks[ticks.length - 1];
  const every = Math.ceil(days.length / 7);
  const shown = days[at];
  const beside = at < days.length / 2
    ? { left: `calc(${(100 * (at + 1)) / days.length}% + 4px)` }
    : { right: `calc(${100 - (100 * at) / days.length}% + 4px)` };
  const numbers = (d) => metrics.map((m) => `${m.label} ${m.show(d[m.key])}`).join(', ');

  return (
    <section className="bp-card">
      <div className="flex justify-between gap-1 border-b border-[var(--color-border)] px-2 py-2 sm:justify-start sm:gap-2" role="group" aria-label="Show">
        {metrics.map((m) => (
          <Reading key={m.key} label={m.label} value={m.show(m.total)} on={m.key === chosen} onClick={() => onChoose(m.key)} />
        ))}
      </div>

      <div className="flex gap-3 px-4 pt-6 pb-4 font-mono text-[11px] text-[var(--color-text-muted)]">
        <div className="relative h-52 w-10 shrink-0 text-right tabular-nums" aria-hidden>
          {ticks.map((t) => (
            <span key={t} className="absolute right-0 translate-y-1/2" style={{ bottom: `${(100 * t) / top}%` }}>{metric.show(t)}</span>
          ))}
        </div>
        <div className="min-w-0 flex-1">
          <div className="relative h-52" onMouseLeave={() => setAt(null)}>
            {ticks.map((t) => (
              <span key={t} className="absolute inset-x-0 border-t border-[var(--color-border)] opacity-60" style={{ bottom: `${(100 * t) / top}%` }} />
            ))}
            <div className="absolute inset-0 flex items-stretch">
              {days.map((d, i) => (
                <button
                  key={d.label}
                  onMouseEnter={() => setAt(i)}
                  onFocus={() => setAt(i)}
                  onBlur={() => setAt(null)}
                  aria-label={`${d.label}: ${numbers(d)}`}
                  className={`flex min-w-0 flex-1 cursor-default items-end justify-center px-px ${at === i ? 'bg-[var(--color-highlight-soft)]' : ''}`}
                >
                  {d[chosen] > 0 && (
                    <span className={`w-full max-w-6 ${at === i ? 'bg-[var(--color-accent-hover)]' : 'bg-[var(--color-accent)]'}`} style={{ height: `max(2px, ${(100 * d[chosen]) / top}%)` }} />
                  )}
                </button>
              ))}
            </div>
            {shown && (
              <dl
                className="pointer-events-none absolute top-0 z-10 w-44 space-y-1 border border-[var(--color-border)] bg-[var(--color-bg-inset)] p-3"
                style={beside}
              >
                <dt className="pb-1 text-[var(--color-text-secondary)]">{shown.label}</dt>
                {metrics.map((m) => (
                  <div key={m.key} className="flex justify-between gap-3">
                    <dt>{m.label}</dt>
                    <dd className={`${m.key === chosen ? 'text-[var(--color-text-primary)]' : 'text-[var(--color-text-secondary)]'}`}>{m.show(shown[m.key])}</dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
          <div className="mt-2 flex" aria-hidden>
            {days.map((d, i) => {
              const back = days.length - 1 - i;
              return (
                <span key={d.label} className={`flex min-w-0 flex-1 ${back || every === 1 ? 'justify-center' : 'justify-end'}`}>
                  {back % every === 0 && <span className={`whitespace-nowrap ${(back / every) % 2 ? 'hidden sm:inline' : ''}`}>{d.label}</span>}
                </span>
              );
            })}
          </div>
        </div>
      </div>
    </section>
  );
}
