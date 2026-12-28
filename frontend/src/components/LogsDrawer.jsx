import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { containerLogs } from '../api';
import { time } from '../lib/format';
import { usePoll } from '../lib/usePoll';
import SidePane from './SidePane.jsx';

const TAIL = 200;
const FOLLOW_MS = 3000;

// Docker prefixes each line with an RFC 3339 timestamp (timestamps=True).
const TS = /^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)?\s/;

function lineTone(line) {
  if (/\b(ERROR|CRITICAL|FATAL|Traceback|Exception|failed|rolling back|not healthy)\b/i.test(line)) return 'text-[var(--color-danger)]';
  if (/\bWARN(ING)?\b/i.test(line)) return 'text-[var(--color-warn)]';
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

/** The last lines of a log in the side pane, optionally following new lines.
 * A container's log by default; pass `title` and `fetchText` for another one
 * (the Deploy tab's deploy logs), and `footer` for what goes under the lines. */
export default function LogsDrawer({ container, title, fetchText, footer, onClose }) {
  const name = title || container?.name;
  const [lines, setLines] = useState(null);
  const [error, setError] = useState('');
  const [follow, setFollow] = useState(false);
  const bodyRef = useRef(null);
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

  return (
    <SidePane
      label={`Logs for ${name}`}
      title={<h3 className="font-mono text-sm lowercase text-[var(--color-text-primary)]">{name}</h3>}
      note={`last ${TAIL} lines`}
      onClose={onClose}
      actions={(
        <>
          <button
            onClick={() => setFollow((f) => !f)}
            className={`btn ${follow ? 'border-[var(--color-ok)] text-[var(--color-ok)]' : 'btn-secondary'}`}
            title={follow ? `Following: new lines every ${FOLLOW_MS / 1000} s` : 'Follow new lines'}
          >
            {follow ? 'Following' : 'Follow'}
          </button>
          <button onClick={load} className="btn btn-secondary">Refresh</button>
        </>
      )}
    >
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
          <p className="bp-loading">Loading…</p>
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
      {footer}
    </SidePane>
  );
}
