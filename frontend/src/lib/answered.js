/** When the dashboard last answered any request, and whether the latest one failed to reach it.
 * The API helpers report every call here, so knowing it costs no requests of its own. */
let state = { at: null, failed: false };
const listeners = new Set();

export function answered(ok) {
  state = ok ? { at: Date.now(), failed: false } : { ...state, failed: true };
  listeners.forEach((f) => f(state));
}

export function lastAnswer() {
  return state;
}

export function onAnswer(f) {
  listeners.add(f);
  return () => listeners.delete(f);
}
