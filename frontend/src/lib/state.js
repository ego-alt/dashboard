/** Service/container states, as the API reports them. */

export const STATE = {
  up: { dot: 'bg-[var(--color-ok)]', text: 'text-[var(--color-ok)]', label: 'up' },
  degraded: { dot: 'bg-[var(--color-warn)]', text: 'text-[var(--color-warn)]', label: 'degraded' },
  starting: { dot: 'bg-[var(--color-warn)]', text: 'text-[var(--color-warn)]', label: 'starting' },
  down: { dot: 'bg-[var(--color-danger)]', text: 'text-[var(--color-danger)]', label: 'down' },
  idle: { dot: 'bg-[var(--color-text-muted)]', text: 'text-[var(--color-text-muted)]', label: 'idle' },
  unknown: { dot: 'bg-[var(--color-text-muted)]', text: 'text-[var(--color-text-muted)]', label: 'unknown' },
};

export const PROBLEM_RANK = { down: 0, degraded: 1, starting: 2, unknown: 2, up: 3 };
