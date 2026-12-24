/** The built-in icon a service's `homehub.icon` label names (book, calendar, music), if any. */
function resolveIconKey(icon) {
  const key = icon?.trim().toLowerCase();
  return key && Object.hasOwn(ICONS, key) ? key : null;
}

function IconShell({ large, children }) {
  return (
    <span
      className={`flex shrink-0 items-center justify-center rounded border border-[var(--color-border)] bg-[var(--color-bg-inset)] text-[var(--color-accent-hover)] ${large ? 'h-12 w-12' : 'h-10 w-10'}`}
    >
      {children}
    </span>
  );
}

function BookIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" className="h-5 w-5" aria-hidden>
      <path
        d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"
        stroke="currentColor"
        stroke-width="1.75"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
      <path
        d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2Z"
        stroke="currentColor"
        stroke-width="1.75"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </svg>
  );
}

function CalendarIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" className="h-5 w-5" aria-hidden>
      <path
        d="M8 2v4M16 2v4M3 10h18M5 4h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z"
        stroke="currentColor"
        stroke-width="1.75"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </svg>
  );
}

function MusicIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" className="h-5 w-5" aria-hidden>
      <path
        d="M9 18V5l12-2v13"
        stroke="currentColor"
        stroke-width="1.75"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
      <circle cx="6" cy="18" r="3" stroke="currentColor" stroke-width="1.75" />
      <circle cx="18" cy="16" r="3" stroke="currentColor" stroke-width="1.75" />
    </svg>
  );
}

const ICONS = {
  book: BookIcon,
  calendar: CalendarIcon,
  music: MusicIcon,
};

function Monogram({ name, large }) {
  const letter = (name || '?').trim().charAt(0).toUpperCase() || '?';
  return <span className={`${large ? 'text-lg' : 'text-sm'} font-semibold`}>{letter}</span>;
}

// An added app's own SVG, used as a mask so it takes the tile's ink colour.
function UrlIcon({ url, large }) {
  const mask = `url("${url}") center / contain no-repeat`;
  return <span className={`block bg-current ${large ? 'h-6 w-6' : 'h-5 w-5'}`} style={{ mask, WebkitMask: mask }} aria-hidden />;
}

/** A tile's icon on its dark chip: the app's own SVG, a built-in icon, or its
 * initial, all in one ink. `large` is the phone-app size (48px instead of 40). */
export default function ServiceIcon({ icon, iconUrl, name, large = false }) {
  const Icon = ICONS[resolveIconKey(icon)];
  return (
    <IconShell large={large}>
      {iconUrl ? <UrlIcon url={iconUrl} large={large} /> : Icon ? <Icon /> : <Monogram name={name} large={large} />}
    </IconShell>
  );
}
