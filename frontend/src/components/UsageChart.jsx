import { useState } from 'preact/hooks';

/** Round steps (1, 2 or 5 times a power of ten, `least` or more) from zero to `max` or just over. */
function scale(max, least) {
  const rough = (max || 1) / 4;
  const ten = 10 ** Math.floor(Math.log10(rough));
  const step = Math.max(least, ten * [1, 2, 5, 10].find((n) => n * ten >= rough));
  return Array.from({ length: Math.max(1, Math.ceil((max || 1) / step - 1e-9)) + 1 }, (_, i) => i * step);
}

/**
 * Totals for the period, one of them drawn day by day: choose a total to see its
 * trend. A day's column shows all its numbers when it's hovered, tapped or focused.
 * `metrics` are `{ key, label, total, note, show, least }`, `days` are
 * `{ label, [key]: number }`.
 */
export default function UsageChart({ metrics, days }) {
  const [chosen, setChosen] = useState(metrics[0].key);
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
      <div className="grid grid-cols-4 border-b border-[var(--color-border)]" role="group" aria-label="Show">
        {metrics.map((m) => (
          <button
            key={m.key}
            onClick={() => setChosen(m.key)}
            aria-pressed={m.key === chosen}
            className={`min-w-0 cursor-pointer border-b-2 px-2 py-2 text-left first:pl-4 sm:px-4 sm:py-3 ${
              m.key === chosen ? 'border-[var(--color-accent)]' : 'border-transparent hover:bg-[var(--color-highlight-soft)]'
            }`}
          >
            <span className={`block text-xs sm:text-sm ${m.key === chosen ? 'text-[var(--color-text-primary)]' : 'text-[var(--color-text-muted)]'}`}>{m.label}</span>
            <span className="block text-base font-semibold sm:mt-1 sm:text-2xl text-[var(--color-text-primary)]">{m.show(m.total)}</span>
            <span className="hidden text-xs text-[var(--color-text-muted)] sm:block">{m.note}</span>
          </button>
        ))}
      </div>

      <div className="flex gap-3 px-4 pt-6 pb-4 text-xs text-[var(--color-text-muted)]">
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
                  <span
                    className={`w-full max-w-6 rounded-t ${at === i ? 'bg-[var(--color-accent-hover)]' : 'bg-[var(--color-accent)]'}`}
                    style={{ height: d[chosen] ? `max(2px, ${(100 * d[chosen]) / top}%)` : 0 }}
                  />
                </button>
              ))}
            </div>
            {shown && (
              <dl
                className="pointer-events-none absolute top-0 z-10 w-44 space-y-1 rounded border border-[var(--color-border)] bg-[var(--color-bg-inset)] p-3 shadow-lg"
                style={beside}
              >
                <dt className="pb-1 text-[var(--color-text-secondary)]">{shown.label}</dt>
                {metrics.map((m) => (
                  <div key={m.key} className="flex justify-between gap-3">
                    <dt>{m.label}</dt>
                    <dd className={`tabular-nums text-[var(--color-text-primary)] ${m.key === chosen ? 'font-semibold' : ''}`}>{m.show(shown[m.key])}</dd>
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
