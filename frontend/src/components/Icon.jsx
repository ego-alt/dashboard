const PATHS = {
  check: 'm5 12.5 4.5 4.5L19 7.5',
  close: 'M6 6l12 12M18 6 6 18',
  open: 'M8 16 16 8M9 8h7v7',
  chevron: 'm6 9 6 6 6-6',
  signOut: 'M10 4H6a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h4M15 8l4 4-4 4M19 12H10',
  power: 'M12 3v8M6.6 6.6a8 8 0 1 0 10.8 0',
  restart: 'M4 12a8 8 0 1 0 2.6-5.9M4 4v4h4',
};

/** The one icon set: 16px on a 24px grid, drawn at one weight in the text's colour. */
export default function Icon({ name, className = '' }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" className={`inline-block h-4 w-4 shrink-0 ${className}`} aria-hidden>
      <path d={PATHS[name]} stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" />
    </svg>
  );
}
