import { useLive } from '../lib/live.jsx';
import { time } from '../lib/format';
import { StateDot } from './Status.jsx';

/** In the top bar, while the page updates by itself: a square mark and when its data last came
 * in. A click pauses or resumes the page. */
export default function Freshness() {
  const { polling, live, stale, at, toggle } = useLive();
  if (!polling) return null;
  const [state, word] = stale ? ['down', 'stale'] : live ? ['up', ''] : ['idle', 'paused'];
  return (
    <button
      type="button"
      onClick={toggle}
      className="bp-fresh"
      aria-live="polite"
      title={live ? 'Updating by itself. Click to pause.' : 'Paused. Click to resume.'}
    >
      <StateDot state={state} />
      {word && <span className={stale ? 'text-[var(--color-danger)]' : ''}>{word}</span>}
      <span>{time(at, { seconds: true }) || '--:--:--'}</span>
    </button>
  );
}
