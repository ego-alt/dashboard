import { createContext } from 'preact';
import { useContext, useEffect, useMemo, useState } from 'preact/hooks';
import { apiJson } from '../api';
import { lastAnswer, onAnswer } from './answered';

const QUIET_MS = 15000;
const Live = createContext(null);

/** Whether the dashboard is answering, held once for the app. Every API call counts, so it asks
 * on its own only after 15 s with none, and only while the tab is visible. It's `stale` when the
 * last request didn't reach it, or nothing has come back for three of those spells. */
export function LiveProvider({ children }) {
  const [heard, setHeard] = useState(lastAnswer);
  const [old, setOld] = useState(false);
  useEffect(() => onAnswer(setHeard), []);
  useEffect(() => {
    setOld(false);
    const since = heard.at ?? Date.now();
    const ask = () => { if (!document.hidden) apiJson('/me').catch(() => {}); };
    const onShow = () => { if (!document.hidden && Date.now() - since >= QUIET_MS) ask(); };
    const asking = setTimeout(ask, since + QUIET_MS - Date.now());
    const ageing = setTimeout(() => setOld(true), since + 3 * QUIET_MS - Date.now());
    document.addEventListener('visibilitychange', onShow);
    return () => {
      clearTimeout(asking);
      clearTimeout(ageing);
      document.removeEventListener('visibilitychange', onShow);
    };
  }, [heard]);
  const value = useMemo(() => ({ at: heard.at, stale: heard.failed || old }), [heard, old]);
  return <Live.Provider value={value}>{children}</Live.Provider>;
}

/** When the dashboard last answered (`at`), and whether that's `stale`. */
export function useLive() {
  const value = useContext(Live);
  if (!value) throw new Error('useLive must be used inside LiveProvider');
  return value;
}
