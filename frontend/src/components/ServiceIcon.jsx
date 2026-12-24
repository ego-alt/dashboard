// Icon ink colours — light enough to read on the dark chip.
const ACCENTS = [
  'text-rose-400', 'text-amber-400', 'text-emerald-400', 'text-sky-400',
  'text-violet-400', 'text-fuchsia-400', 'text-teal-400', 'text-indigo-400',
];

function hashSlug(slug) {
  let h = 0;
  for (const ch of slug) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return h;
}

function accentFor(slug) {
  return ACCENTS[hashSlug(slug) % ACCENTS.length];
}

function IconShell({ slug, accent, large, children }) {
  const text = accentFor(slug);
  return (
    <span
      className={`flex shrink-0 items-center justify-center border ${large ? 'h-12 w-12 rounded-xl' : 'h-10 w-10 rounded-lg'}`}
      style={{ background: 'var(--color-bg-inset)', borderColor: 'var(--color-border)' }}
    >
      <span className={accent ? undefined : text} style={accent ? { color: accent } : undefined}>{children}</span>
    </span>
  );
}

function Monogram({ name, slug, accent, large }) {
  const letter = (name || '?').trim().charAt(0).toUpperCase() || '?';
  const text = accent ? '' : accentFor(slug);
  return (
    <IconShell slug={slug} accent={accent} large={large}>
      <span className={`${large ? 'text-lg' : 'text-sm'} font-semibold tracking-tight ${text}`}>{letter}</span>
    </IconShell>
  );
}

// An app's own SVG, used as a mask so it takes the tile's ink colour.
function UrlIcon({ url, large }) {
  const mask = `url("${url}") center / contain no-repeat`;
  return <span className={`block bg-current ${large ? 'h-6 w-6' : 'h-5 w-5'}`} style={{ mask, WebkitMask: mask }} aria-hidden />;
}

/** A tile's icon on its dark chip: the app's own SVG, or its
 * initial. `large` is the phone-app size (48px instead of 40). */
export default function ServiceIcon({ iconUrl, accent, name, slug, large = false }) {
  if (iconUrl) {
    return (
      <IconShell slug={slug} accent={accent} large={large}>
        <UrlIcon url={iconUrl} large={large} />
      </IconShell>
    );
  }
  return <Monogram name={name} slug={slug} accent={accent} large={large} />;
}
