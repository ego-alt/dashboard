import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { containerLogs } from '../api';
import { time } from '../lib/format';
import { usePoll } from '../lib/usePoll';

const TAIL = 200;
// Wide screens get a side pane that pushes the page over (see .logs-pane in
// index.css); narrower ones a full-screen overlay.
const PANE_QUERY = '(min-width: 1024px)';
const FOLLOW_MS = 3000;

// Docker prefixes each line with an RFC 3339 timestamp (timestamps=True).
const TS = /^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)?\s/;

function lineTone(line) {
  if (/\b(ERROR|CRITICAL|FATAL|Traceback|Exception|failed|rolling back|not healthy)\b/i.test(line)) return 'text-[var(--color-danger)]';
  if (/\bWARN(ING)?\b/i.test(line)) return 'text-amber-300';
  return 'text-[var(--color-text-secondary)]';
}

function parse(text) {
  return text
    .split('\n')
    .filter(Boolean)
    .map((raw) => {
      const m = raw.match(TS);
      if (!m) return { time: '', text: raw };
      return {
        time: time(`${m[1]}${m[3] || 'Z'}`, { seconds: true }),
        text: raw.slice(m[0].length),
      };
    });
}

/** The last lines of a log, optionally following new lines: a side pane on
 * desktop (the page moves over; you can keep using it), a full-screen overlay
 * on phones. Escape or × closes it, and on phones a tap outside too.
 * A container's log by default; pass `title` and `fetchText` for another one
 * (the Deploy tab's), `still` if it never grows, and `children` for a bar above it. */
export default function LogsDrawer({ container, title, fetchText, still = false, children, onClose }) {
  const name = title || container.title;
  const [lines, setLines] = useState(null);
  const [error, setError] = useState('');
  const [follow, setFollow] = useState(false);
  const bodyRef = useRef(null);
  const panelRef = useRef(null);
  const stick = useRef(true);

  const load = useCallback(async () => {
    try {
      const text = fetchText ? await fetchText() : (await containerLogs(container.id, TAIL)).logs;
      setLines(parse(text || ''));
      setError('');
    } catch (e) {
      setError(e.body?.detail || 'Couldn\u2019t load the logs.');
    }
  }, [container?.id, fetchText]);

  // Switching containers keeps the old lines up until the new ones arrive,
  // rather than flashing "Loading…".
  useEffect(() => {
    stick.current = true;
    load();
  }, [load]);

  usePoll(load, FOLLOW_MS, follow);

  // Keep the newest line in view unless the reader has scrolled up.
  useEffect(() => {
    const el = bodyRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [lines]);

  // Make room for the pane while it's open.
  useEffect(() => {
    document.body.classList.add('logs-pane-open');
    return () => document.body.classList.remove('logs-pane-open');
  }, []);

  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose();
    const onDown = (e) => {
      if (window.matchMedia(PANE_QUERY).matches) return; // a pane, not a modal
      if (panelRef.current && !panelRef.current.contains(e.target)) onClose();
    };
    document.addEventListener('keydown', onKey);
    document.addEventListener('pointerdown', onDown);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('pointerdown', onDown);
    };
  }, [onClose]);

  return (
    <aside
      ref={panelRef}
      aria-label={`Logs for ${name}`}
      className="logs-pane fixed inset-y-0 right-0 z-40 flex w-full flex-col border-l border-[var(--color-border)] bg-[var(--color-bg-elevated)]"
    >
      {/* Same height and rule as the top bar, so the two line up; lighter
          than the log body below it. */}
      <header className="flex h-[55px] shrink-0 items-center gap-3 border-b border-[var(--color-border)] px-4">
        <h3 className="font-mono text-sm text-[var(--color-text-primary)]">{name}</h3>
        {!still && <span className="hidden text-xs text-[var(--color-text-muted)] sm:inline">last {TAIL} lines</span>}
        <div className="ml-auto flex items-center gap-2">
          {!still && (
            <>
              <button
                onClick={() => setFollow((f) => !f)}
                className={`btn text-xs ${follow ? 'border-green-500/40 bg-green-500/10 text-green-300' : 'btn-secondary'}`}
                title={follow ? `Following: new lines every ${FOLLOW_MS / 1000} s` : 'Follow new lines'}
              >
                {follow ? 'Following' : 'Follow'}
              </button>
              <button onClick={load} className="btn btn-secondary text-xs">
                Refresh
              </button>
            </>
          )}
          <button onClick={onClose} className="btn btn-ghost" aria-label="Close logs" title="Close (Esc)">
            ×
          </button>
        </div>
      </header>
      {children && <div className="border-b border-[var(--color-border)] px-4 py-3">{children}</div>}
      {error && <p className="px-4 pt-3 text-sm text-[var(--color-danger)]">{error}</p>}
      <div
        ref={bodyRef}
        onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
        }}
        className="flex-1 overflow-auto bg-[var(--color-bg-inset)] px-4 py-3 font-mono text-xs leading-5"
      >
        {lines === null ? (
          <p className="text-[var(--color-text-muted)]">Loading…</p>
        ) : lines.length === 0 ? (
          <p className="text-[var(--color-text-muted)]">No log lines.</p>
        ) : (
          lines.map((l, i) => (
            <div key={i} className="flex gap-3 whitespace-pre-wrap break-all">
              <span className="shrink-0 text-[var(--color-text-muted)]">{l.time}</span>
              <span className={lineTone(l.text)}>{l.text}</span>
            </div>
          ))
        )}
      </div>
    </aside>
  );
}
