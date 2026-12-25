import { Fragment } from 'preact';
import { useState } from 'preact/hooks';

/**
 * The one table for a card's rows. `columns` are `{ key, label, right, wide, className }`:
 * `right` for numbers, `wide` for one that phones leave out. `rows` hold an `id`
 * and a cell for each column's `key`; one with a `detail` opens to show it.
 * Columns marked `sorts` have headings that call `onSort`; `sort` is the one in use.
 */
export default function Table({ columns, rows, sort, onSort }) {
  const [open, setOpen] = useState(null);
  const wide = columns.filter((c) => c.wide).length;
  const cell = (c) => `truncate px-3 py-2 first:pl-4 last:pr-4 ${c.right ? 'text-right' : ''} ${c.wide ? 'hidden sm:table-cell' : ''} ${c.className ?? ''}`;
  const text = (c, i) => (i === 0 ? 'font-mono lowercase text-[var(--color-text-primary)]' : `text-[var(--color-text-secondary)] ${c.right ? 'font-mono text-xs' : ''}`);
  return (
    <table className="w-full table-fixed text-sm">
      <thead className="bg-[var(--color-bg-inset)] text-left text-[var(--color-text-muted)]">
        <tr>
          {columns.map((c) => (
            <th key={c.key} scope="col" aria-sort={sort === c.key ? 'descending' : undefined} className={`${cell(c)} font-medium`}>
              {c.sorts ? (
                <button type="button" onClick={() => onSort(c.key)} className={`cursor-pointer hover:text-[var(--color-text-primary)] ${sort === c.key ? 'text-[var(--color-text-primary)] underline decoration-[var(--color-accent)] underline-offset-4' : ''}`}>
                  {c.label}
                </button>
              ) : c.label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody className="divide-y divide-[var(--color-border)]">
        {rows.map((r) => (
          <Fragment key={r.id}>
            <tr
              className={`hover:bg-[var(--color-highlight-soft)] ${r.detail ? 'cursor-pointer' : ''}`}
              onClick={r.detail && (() => setOpen(open === r.id ? null : r.id))}
            >
              {columns.map((c, i) => (
                <td key={c.key} className={`${cell(c)} ${text(c, i)}`}>
                  {i === 0 && r.detail ? <button type="button" aria-expanded={open === r.id} className="max-w-full cursor-pointer truncate align-bottom lowercase">{r[c.key]}</button> : r[c.key]}
                </td>
              ))}
            </tr>
            {r.detail && open === r.id && (
              <tr className="bg-[var(--color-bg-inset)]">
                <td colSpan={columns.length - wide} className="px-4 py-2">{r.detail}</td>
                {wide > 0 && <td colSpan={wide} className="hidden sm:table-cell" />}
              </tr>
            )}
          </Fragment>
        ))}
      </tbody>
    </table>
  );
}
