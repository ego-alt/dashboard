import { useState } from 'preact/hooks';
import Icon from './Icon.jsx';

export function Chevron({ open }) {
  return <Icon name="chevron" className={`text-[var(--color-text-muted)] ${open ? 'rotate-180' : ''}`} />;
}

/** A row of a list on phones: its name and state, and the rest when tapped.
 * One with a `problem` starts open. */
export default function FoldRow({ name, aside, problem = false, children }) {
  const [chosen, setChosen] = useState(null);
  const open = chosen ?? problem;
  return (
    <li>
      <button
        onClick={() => setChosen(!open)}
        aria-expanded={open}
        className="flex min-h-11 w-full cursor-pointer items-center gap-3 px-4 py-2 text-left"
      >
        <span className="min-w-0 flex-1 truncate text-sm text-[var(--color-text-primary)]">{name}</span>
        {aside}
        <Chevron open={open} />
      </button>
      {open && <div className="space-y-2 px-4 pb-2 text-sm text-[var(--color-text-secondary)]">{children}</div>}
    </li>
  );
}
