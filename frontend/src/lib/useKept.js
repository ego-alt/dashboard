import { useCallback, useState } from 'preact/hooks';

let kept = new Map();

/** Forgets what every page showed, so the next person to sign in never sees it. */
export function forgetKept() {
  kept = new Map();
}

/** `useState` for what a page loads: coming back to the page starts from what it last showed. */
export function useKept(key, initial) {
  const [store] = useState(() => kept);
  const [value, setValue] = useState(() => {
    if (!store.has(key)) store.set(key, initial);
    return store.get(key);
  });
  const set = useCallback((next) => {
    store.set(key, typeof next === 'function' ? next(store.get(key)) : next);
    setValue(store.get(key));
  }, [store, key]);
  return [value, set];
}
