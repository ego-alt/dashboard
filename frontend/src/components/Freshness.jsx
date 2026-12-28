import { useLastAnswer, useStale } from '../lib/live.jsx';
import { time } from '../lib/format';
import { StateDot } from './Status.jsx';

/** In the top bar on every page: a square mark and when the dashboard last answered. */
export default function Freshness() {
  const { at } = useLastAnswer();
  const stale = useStale();
  return (
    <span className="bp-fresh" aria-live="polite" title={stale ? 'The dashboard isn’t answering.' : 'When the dashboard last answered.'}>
      <StateDot state={stale ? 'down' : 'up'} />
      {stale && <span className="text-[var(--color-danger)]">offline</span>}
      <span>{time(at, { seconds: true }) || '--:--:--'}</span>
    </span>
  );
}
