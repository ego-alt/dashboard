/**
 * The one table for a card's rows. `columns` are `{ key, label, right, wide, className }`:
 * `right` for numbers, `wide` for one that phones leave out. `rows` hold a cell for each
 * column's `key`, and `id`, and `onClick` and `chosen` if they can be chosen.
 */
export default function Table({ columns, rows }) {
  const cell = (c) => `truncate px-3 py-2 first:pl-4 last:pr-4 ${c.right ? 'text-right' : ''} ${c.wide ? 'hidden sm:table-cell' : ''} ${c.className ?? ''}`;
  return (
    <table className="w-full table-fixed text-sm">
      <thead className="bg-[var(--color-bg-inset)] text-left text-[var(--color-text-muted)]">
        <tr>
          {columns.map((c) => (
            <th key={c.key} scope="col" className={`${cell(c)} font-medium`}>{c.label}</th>
          ))}
        </tr>
      </thead>
      <tbody className="divide-y divide-[var(--color-border)]">
        {rows.map((r) => (
          <tr
            key={r.id}
            onClick={r.onClick}
            className={`hover:bg-[var(--color-highlight-soft)] ${r.onClick ? 'cursor-pointer' : ''} ${r.chosen ? 'bg-[var(--color-highlight-soft)]' : ''}`}
          >
            {columns.map((c, i) => (
              <td
                key={c.key}
                className={`${cell(c)} ${
                  i === 0 ? 'font-mono lowercase text-[var(--color-text-primary)]' : `text-[var(--color-text-secondary)] ${c.right ? 'font-mono text-xs' : ''}`
                }`}
              >
                {i === 0 && r.onClick ? <button aria-pressed={r.chosen} className="cursor-pointer lowercase">{r[c.key]}</button> : r[c.key]}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
