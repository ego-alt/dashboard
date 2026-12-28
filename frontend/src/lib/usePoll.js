import { useCallback, useEffect, useRef, useState } from 'preact/hooks';

/** True while the tab is visible — polling pauses for a backgrounded tab. */
export function usePageVisible() {
  const [visible, setVisible] = useState(() => !document.hidden);
  useEffect(() => {
    const onVis = () => setVisible(!document.hidden);
    document.addEventListener('visibilitychange', onVis);
    return () => document.removeEventListener('visibilitychange', onVis);
  }, []);
  return visible;
}

/**
 * Call `fn` every `ms` while `enabled` and the tab is visible, and once more
 * when the tab comes back. Never stacks a call on top of one in flight.
 */
export function usePoll(fn, ms, enabled = true) {
  const visible = usePageVisible();
  const fnRef = useRef(fn);
  const busy = useRef(false);
  useEffect(() => {
    fnRef.current = fn;
  });
  useEffect(() => {
    if (!enabled || !visible) return undefined;
    const tick = async () => {
      if (busy.current) return;
      busy.current = true;
      try {
        await fnRef.current();
      } finally {
        busy.current = false;
      }
    };
    tick();
    const id = setInterval(tick, ms);
    return () => clearInterval(id);
  }, [ms, enabled, visible]);
}

/** Re-render every `ms`, for "updated 3 s ago" style labels. */
export function useNow(ms = 1000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(id);
  }, [ms]);
  return now;
}

/**
 * How fresh a page's data is, for its bar: when it last came in (`done`), whether the last try
 * failed (`fail`) or it's older than three polls of `ms`, and whether it's paused.
 */
export function useFreshness(ms) {
  const [live, setLive] = useState(true);
  const [at, setAt] = useState(null);
  const [failed, setFailed] = useState(false);
  const [old, setOld] = useState(false);
  useEffect(() => {
    setOld(false);
    if (!live || at == null) return undefined;
    const id = setTimeout(() => setOld(true), at + 3 * ms - Date.now());
    return () => clearTimeout(id);
  }, [at, live, ms]);
  const done = useCallback(() => {
    setAt(Date.now());
    setFailed(false);
  }, []);
  const fail = useCallback(() => setFailed(true), []);
  const toggle = useCallback(() => setLive((v) => !v), []);
  return { live, toggle, at, done, fail, stale: failed || old };
}
