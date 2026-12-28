import { createContext } from 'preact';
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { usePoll } from './usePoll';

const Live = createContext(null);

/** The page on screen's live data, held once for the app: whether it updates by itself (the top
 * bar pauses it), when it last came in, and whether that's stale: the last try failed, or three
 * polls went by without one. */
export function LiveProvider({ children }) {
  const [live, setLive] = useState(true);
  const [page, setPage] = useState(null);   // { at, failed, ms } while a page polls
  const [old, setOld] = useState(false);
  const at = page?.at ?? null;
  const ms = page?.ms;
  useEffect(() => {
    setOld(false);
    if (!live || at == null) return undefined;
    const id = setTimeout(() => setOld(true), at + 3 * ms - Date.now());
    return () => clearTimeout(id);
  }, [live, at, ms]);
  const toggle = useCallback(() => setLive((v) => !v), []);
  const value = useMemo(
    () => ({ live, toggle, setLive, setPage, polling: page !== null, at, stale: !!page && (page.failed || old) }),
    [live, toggle, page, at, old],
  );
  return <Live.Provider value={value}>{children}</Live.Provider>;
}

/** The page's live state: `live`, `toggle`, `at`, `stale` and whether a page is `polling`. */
export function useLive() {
  const value = useContext(Live);
  if (!value) throw new Error('useLive must be used inside LiveProvider');
  return value;
}

/** Call `load` every `ms` while the page is live, and keep the top bar's freshness by whether it
 * resolves or throws. Returns it tracked the same way, to call at other times too; that never
 * throws. With `track: false`, a page's other polls only follow the pause. */
export function useLivePoll(load, ms, { track = true } = {}) {
  const { live, setLive, setPage } = useLive();
  const loadRef = useRef(load);
  const msRef = useRef(ms);
  useEffect(() => {
    loadRef.current = load;
    msRef.current = ms;
  });
  useEffect(() => {
    if (!track) return undefined;
    setLive(true);
    setPage({ at: null, failed: false, ms: msRef.current });
    return () => setPage(null);
  }, [track, setLive, setPage]);
  const run = useCallback(async (...args) => {
    try {
      await loadRef.current(...args);
      if (track) setPage({ at: Date.now(), failed: false, ms: msRef.current });
    } catch {
      if (track) setPage((p) => ({ at: p?.at ?? null, failed: true, ms: msRef.current }));
    }
  }, [track, setPage]);
  usePoll(run, ms, live);
  return run;
}
