import { useState } from 'preact/hooks';

/** Round steps (1, 2 or 5 times a power of ten, `least` or more) from zero to `max` or just over. */
function scale(max, least) {
  const rough = (max || 1) / 4;
  const ten = 10 ** Math.floor(Math.log10(rough));
  const step = Math.max(least, ten * [1, 2, 5, 10].find((n) => n * ten >= rough));
  return Array.from({ length: Math.max(1, Math.ceil((max || 1) / step - 1e-9)) + 1 }, (_, i) => i * step);
}

/** The square that says which series a name is. */
export function Swatch({ colour }) {
  return <span className="mr-2 inline-block h-2 w-2" style={{ background: colour }} />;
}

/**
 * A bar a day, divided by series. Hover, tap or focus a day for its numbers.
 * `series` are `{ name, colour, values }` with a value for each of `days`;
 * `show` writes a value, `least` is the smallest step between gridlines.
 */
export default function StackedBars({ days, series, unit, show, least }) {
  const [at, setAt] = useState(null);
  const totals = days.map((_, i) => series.reduce((n, s) => n + s.values[i], 0));
  const ticks = scale(Math.max(...totals), least);
  const top = ticks[ticks.length - 1];
  const every = Math.ceil(days.length / 7);
  const beside = at < days.length / 2
    ? { left: `calc(${(100 * (at + 1)) / days.length}% + 4px)` }
    : { right: `calc(${100 - (100 * at) / days.length}% + 4px)` };

  return (
    <div className="px-4 pt-3 pb-4 font-mono text-[11px] text-[var(--color-text-muted)]">
      <div>{unit}</div>
      <div className="mt-3 flex gap-3">
        <div className="relative h-60 w-9 shrink-0 text-right" aria-hidden>
          {ticks.map((t) => (
            <span key={t} className="absolute right-0 translate-y-1/2" style={{ bottom: `${(100 * t) / top}%` }}>{show(t)}</span>
          ))}
        </div>
        <div className="min-w-0 flex-1">
          <div className="relative h-60 border-b border-l border-[var(--color-text-muted)]" onMouseLeave={() => setAt(null)}>
            {ticks.slice(1).map((t) => (
              <span key={t} className="absolute inset-x-0 border-t border-[var(--color-border)]" style={{ bottom: `${(100 * t) / top}%` }} />
            ))}
            <div className="absolute inset-0 flex items-stretch">
              {days.map((day, i) => (
                <button
                  key={day}
                  onMouseEnter={() => setAt(i)}
                  onFocus={() => setAt(i)}
                  onBlur={() => setAt(null)}
                  aria-label={`${day}: ${show(totals[i])} ${unit}`}
                  className={`flex min-w-0 flex-1 cursor-default flex-col-reverse items-center ${at === i ? 'bg-[var(--color-highlight-soft)]' : ''}`}
                >
                  {series.map((s) => s.values[i] > 0 && (
                    <span
                      key={s.name}
                      className={`w-3/5 max-w-14 border-[var(--color-bg-elevated)] ${days.length > 31 ? '' : 'border-t'}`}
                      style={{ height: `${(100 * s.values[i]) / top}%`, background: s.colour }}
                    />
                  ))}
                </button>
              ))}
            </div>
            {at !== null && days[at] && (
              <table className="pointer-events-none absolute top-0 z-10 w-44 border border-[var(--color-border)] bg-[var(--color-bg-inset)]" style={beside}>
                <tbody>
                  <tr className="border-b border-[var(--color-border)] text-[var(--color-text-primary)]">
                    <th className="px-2.5 py-1.5 text-left font-normal">{days[at]}</th>
                    <td className="px-2.5 py-1.5 text-right">{show(totals[at])}</td>
                  </tr>
                  {series.map((s) => s.values[at] > 0 && (
                    <tr key={s.name}>
                      <th className="px-2.5 py-1 text-left font-normal lowercase"><Swatch colour={s.colour} />{s.name}</th>
                      <td className="px-2.5 py-1 text-right text-[var(--color-text-secondary)]">{show(s.values[at])}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <div className="flex" aria-hidden>
            {days.map((day, i) => {
              const back = days.length - 1 - i;
              if (back % every) return <span key={day} className="flex-1" />;
              return (
                <span key={day} className={`flex min-w-0 flex-1 flex-col ${back || every === 1 ? 'items-center' : 'items-end'} ${(back / every) % 2 ? 'invisible sm:visible' : ''}`}>
                  <span className="h-1.5 border-l border-[var(--color-text-muted)]" />
                  <span className="mt-1 whitespace-nowrap">{day}</span>
                </span>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
