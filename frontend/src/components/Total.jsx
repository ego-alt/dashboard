/** One of the four totals across the top of a card. `on` is whether it's the one being shown, where one can be chosen. */
export default function Total({ label, value, note, on, onClick }) {
  const Tag = onClick ? 'button' : 'div';
  return (
    <Tag
      onClick={onClick}
      aria-pressed={on}
      className={`min-w-0 border-b-2 px-2 py-2 text-left first:pl-4 sm:px-4 sm:py-3 ${on ? 'border-[var(--color-accent)]' : 'border-transparent'} ${
        onClick ? 'cursor-pointer' : ''
      } ${onClick && !on ? 'hover:bg-[var(--color-highlight-soft)]' : ''}`}
    >
      <span className={`block text-xs sm:text-sm ${on ? 'text-[var(--color-text-primary)]' : 'text-[var(--color-text-muted)]'}`}>{label}</span>
      <span className="block text-base font-semibold text-[var(--color-text-primary)] sm:mt-1 sm:text-2xl">{value}</span>
      <span className="hidden text-xs text-[var(--color-text-muted)] sm:block">{note}</span>
    </Tag>
  );
}
