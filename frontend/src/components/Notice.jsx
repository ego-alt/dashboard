import { useEffect } from 'preact/hooks';
import Icon from './Icon.jsx';

/** What came of something you did, over the page so it's in view wherever you did it.
 * `notice` is { text, bad?, undo? } or null; it goes by itself. */
export default function Notice({ notice, onClose }) {
  useEffect(() => {
    if (!notice) return undefined;
    const id = setTimeout(onClose, notice.undo || notice.bad ? 12_000 : 6000);
    return () => clearTimeout(id);
  }, [notice, onClose]);
  if (!notice) return null;
  return (
    <div
      role={notice.bad ? 'alert' : 'status'}
      className="bp-card bp-notice inset-x-4 z-50 mx-auto flex max-w-md items-center gap-3 py-1 pl-4 pr-1 text-sm"
    >
      <span className={`flex-1 py-1.5 ${notice.bad ? 'text-[var(--color-danger)]' : 'text-[var(--color-text-primary)]'}`}>{notice.text}</span>
      {notice.undo && (
        <button
          onClick={() => {
            onClose();
            notice.undo();
          }}
          className="btn-link underline"
        >
          Undo
        </button>
      )}
      <button onClick={onClose} className="btn btn-ghost" aria-label="Dismiss">
        <Icon name="close" />
      </button>
    </div>
  );
}
