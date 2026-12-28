import { createContext } from 'preact';
import { useContext, useEffect, useState } from 'preact/hooks';
import { apiJson } from '../api';
import { lastAnswer, onAnswer } from './answered';
import { usePoll } from './usePoll';

const QUIET_MS = 15000;
const Stale = createContext(false);

/** Whether the dashboard has stopped answering, held once for the app: the last request didn't
 * reach it, or nothing has come back for three quiet spells. Every API call counts, so it asks
 * on its own only after 15 s with none, and only while the tab is visible. */
export function LiveProvider({ children }) {
  const [stale, setStale] = useState(false);
  useEffect(() => onAnswer((a) => setStale(a.failed)), []);
  usePoll(() => {
    const { at, failed } = lastAnswer();
    const quiet = at == null ? Infinity : Date.now() - at;
    setStale(failed || (at != null && quiet >= 3 * QUIET_MS));
    return quiet >= QUIET_MS ? apiJson('/me').catch(() => {}) : undefined;
  }, QUIET_MS);
  return <Stale.Provider value={stale}>{children}</Stale.Provider>;
}

/** Whether the dashboard has stopped answering. Changes only when that does. */
export const useStale = () => useContext(Stale);

/** When the dashboard last answered, and whether the last request failed: re-renders on each. */
export function useLastAnswer() {
  const [answer, setAnswer] = useState(lastAnswer);
  useEffect(() => onAnswer(setAnswer), []);
  return answer;
}
