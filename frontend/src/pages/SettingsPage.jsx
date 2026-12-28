import { focus } from '../lib/focus';
import { useCallback, useEffect, useState } from 'preact/hooks';
import { useAuth } from '../auth.jsx';
import Panel from '../components/Panel.jsx';
import { ago, clock, day, device } from '../lib/format';
import { useKept } from '../lib/useKept';
import {
  changePassword,
  createApiToken,
  deleteApiToken,
  disableTotp,
  enableTotp,
  listApiTokens,
  listSessions,
  notifications,
  loginEvents,
  regenerateRecoveryCodes,
  revokeOtherSessions,
  revokeSession,
  setupTotp,
  subscribePush,
  testPush,
  unsubscribePush,
} from '../api';

function RecoveryCodes({ codes, onDone }) {
  const [copied, setCopied] = useState(false);
  const text = codes.join('\n');
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }
  function download() {
    const url = URL.createObjectURL(
      new Blob([`Home recovery codes (each works once)\n\n${text}\n`], { type: 'text/plain' }),
    );
    const a = document.createElement('a');
    a.href = url;
    a.download = 'home-recovery-codes.txt';
    a.click();
    URL.revokeObjectURL(url);
  }
  return (
    <div className="space-y-3">
      <p className="text-sm font-medium text-[var(--color-warn)]">
        Save these recovery codes somewhere safe. They won't be shown again. Each one
        signs you in once if you lose your authenticator.
      </p>
      <ul className="grid grid-cols-2 gap-2 rounded-lg bg-[var(--color-warn-soft)] p-3 font-mono text-sm text-[var(--color-warn)]">
        {codes.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-2">
        <button onClick={copy} className="btn btn-secondary">
          {copied ? 'Copied' : 'Copy'}
        </button>
        <button onClick={download} className="btn btn-secondary">
          Download .txt
        </button>
        <button onClick={onDone} className="btn btn-primary">
          I've saved them
        </button>
      </div>
    </div>
  );
}

/**
 * Account settings: password, 2FA, where you're signed in, and API
 * tokens.
 *
 * 2FA enrollment:
 *   1. "Set up 2FA" -> POST /auth/totp/setup -> secret + provisioning URI +
 *      a server-rendered SVG QR code.
 *   2. The user scans the QR with an authenticator app and enters the code.
 *   3. POST /auth/totp/enable -> the one-time recovery codes, shown until the
 *      user says they've saved them.
 */
export default function SettingsPage() {
  return (
    <div>
      <div className="space-y-6">
      <PasswordSection />
      <TwoFactorSection />
      <SessionsSection />
      <NotificationsSection />
      <ApiTokensSection />
      </div>
    </div>
  );
}

// Fields share the row's spare width, like the Users add form.
const FIELD = 'flex w-full min-w-0 flex-col text-xs text-[var(--color-text-muted)] sm:flex-1';

function PasswordSection() {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [show, setShow] = useState(false);
  const [signOutOthers, setSignOutOthers] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState('');

  async function onSubmit(e) {
    e.preventDefault();
    setBusy(true);
    setError('');
    setDone('');
    try {
      const r = await changePassword(current, next, signOutOthers);
      setCurrent('');
      setNext('');
      setDone(
        r.sessions_ended
          ? `Password changed. Signed out ${r.sessions_ended} other ${r.sessions_ended === 1 ? 'session' : 'sessions'}.`
          : 'Password changed.',
      );
    } catch (err) {
      const d = err.body?.detail;
      setError(d ? d.charAt(0).toUpperCase() + d.slice(1) + '.' : 'Couldn’t change your password.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Panel title="Password">
      {/* One row, like the Users add form: fields, options, button. */}
      <form
        onSubmit={onSubmit}
        className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end"
      >
        <label className={FIELD}>
          Current password
          <input
            type={show ? 'text' : 'password'}
            autoComplete="current-password"
            value={current}
            onInput={(e) => setCurrent(e.target.value)}
            className="input mt-1"
          />
        </label>
        <label className={FIELD}>
          New password
          <input
            type={show ? 'text' : 'password'}
            autoComplete="new-password"
            value={next}
            onInput={(e) => setNext(e.target.value)}
            placeholder="8+ characters"
            className="input mt-1"
          />
        </label>
        <span className="flex h-[30px] items-center gap-4 text-sm text-[var(--color-text-secondary)]">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} />
            Show
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={signOutOthers}
              onChange={(e) => setSignOutOthers(e.target.checked)}
            />
            Sign out other devices
          </label>
        </span>
        <button
          type="submit"
          disabled={busy || !current || next.length < 8}
          className="btn btn-primary self-start sm:self-auto"
        >
          {busy ? 'Changing…' : 'Change password'}
        </button>
        {error && <p className="w-full text-sm text-[var(--color-danger)]">{error}</p>}
        {done && <p className="w-full text-sm text-[var(--color-text-secondary)]">{done}</p>}
      </form>
    </Panel>
  );
}

function TwoFactorSection() {
  const { user, refresh } = useAuth();
  const [enrollment, setEnrollment] = useState(null); // { secret, uri, qr_svg }
  const [code, setCode] = useState('');
  const [recoveryCodes, setRecoveryCodes] = useState(null);
  const [mode, setMode] = useState(null); // null | 'regenerate' | 'disable'
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  function reset() {
    setMode(null);
    setCode('');
    setError('');
  }

  async function onStartSetup() {
    setBusy(true);
    setError('');
    try {
      setEnrollment(await setupTotp());
    } catch {
      setError('Couldn’t start 2FA setup.');
    } finally {
      setBusy(false);
    }
  }

  async function onConfirmEnable(e) {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const body = await enableTotp(code);
      setRecoveryCodes(body.recovery_codes);
      setEnrollment(null);
      setCode('');
      await refresh();
    } catch (err) {
      setError(err.status === 400 ? 'Wrong code.' : 'Couldn’t turn on 2FA.');
    } finally {
      setBusy(false);
    }
  }

  async function onCodeSubmit(e) {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      if (mode === 'regenerate') {
        const body = await regenerateRecoveryCodes(code);
        setRecoveryCodes(body.recovery_codes);
      } else {
        await disableTotp(code);
      }
      reset();
      await refresh();
    } catch (err) {
      setError(err.status === 400 ? 'Wrong code.' : 'Something went wrong. Try again.');
    } finally {
      setBusy(false);
    }
  }

  const left = user?.totp_recovery_left;

  return (
    <Panel
      title="Two-factor authentication"
      aside={
        <span
          className={`rounded-[var(--radius-sm)] px-2 py-px text-xs ${
            user?.totp_enabled
              ? 'bg-[var(--color-ok-soft)] text-[var(--color-ok)]'
              : 'bg-[var(--color-bg-inset)] text-[var(--color-text-secondary)]'
          }`}
        >
          {user?.totp_enabled ? 'On' : 'Off'}
        </span>
      }
    >

      {recoveryCodes ? (
        <RecoveryCodes codes={recoveryCodes} onDone={() => setRecoveryCodes(null)} />
      ) : !user?.totp_enabled && !enrollment ? (
        <>
          <p className="mb-3 text-sm text-[var(--color-text-secondary)]">
            Add a second factor (TOTP) on top of your password. Use an authenticator app
            like 1Password, Bitwarden, or Google Authenticator.
          </p>
          <button onClick={onStartSetup} disabled={busy} className="btn btn-primary">
            Set up 2FA
          </button>
          {error && <p className="mt-3 text-sm text-[var(--color-danger)]">{error}</p>}
        </>
      ) : enrollment ? (
        <div className="space-y-4">
          <p className="text-sm text-[var(--color-text-secondary)]">
            Scan the QR code with your authenticator app, then enter the 6-digit code it
            shows.
          </p>
          {/* The SVG is black modules on a transparent background: give it a
              white tile, or it's invisible (and unscannable) on the dark card. */}
          <div
            className="mx-auto h-52 w-52 rounded bg-white p-3 [&_svg]:h-full [&_svg]:w-full"
            dangerouslySetInnerHTML={{ __html: enrollment.qr_svg }}
          />
          <details className="text-sm text-[var(--color-text-secondary)]">
            <summary className="cursor-pointer">Can't scan? Show secret</summary>
            <code className="mt-2 block break-all rounded bg-[var(--color-bg-inset)] p-2 font-mono text-xs">
              {enrollment.secret}
            </code>
          </details>
          <form onSubmit={onConfirmEnable} className="space-y-3">
            <input
              ref={focus}
              autoComplete="one-time-code"
              inputMode="numeric"
              value={code}
              onInput={(e) => setCode(e.target.value)}
              placeholder="123456"
              className="input font-mono"
            />
            {error && <p className="text-sm text-[var(--color-danger)]">{error}</p>}
            <button type="submit" disabled={busy || !code} className="btn btn-primary">
              {busy ? 'Verifying…' : 'Turn on'}
            </button>
            <button
              type="button"
              onClick={() => {
                setEnrollment(null);
                reset();
              }}
              className="btn btn-secondary ml-2"
            >
              Cancel
            </button>
          </form>
        </div>
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-[var(--color-text-secondary)]">
            Signing in asks for a code from your authenticator app.{' '}
            {left != null && (
              <span className={left <= 2 ? 'text-[var(--color-warn)]' : ''}>
                {left} recovery {left === 1 ? 'code' : 'codes'} left.
              </span>
            )}
          </p>
          {mode ? (
            <form onSubmit={onCodeSubmit} className="space-y-3">
              <p className="text-sm text-[var(--color-text-secondary)]">
                {mode === 'regenerate'
                  ? 'Enter a code from your authenticator app. Your old recovery codes will stop working.'
                  : 'To turn 2FA off, enter a code from your authenticator app or a recovery code.'}
              </p>
              <input
                ref={focus}
                autoComplete="one-time-code"
                value={code}
                onInput={(e) => setCode(e.target.value)}
                placeholder="123456"
                className="input font-mono"
              />
              {error && <p className="text-sm text-[var(--color-danger)]">{error}</p>}
              <div className="flex gap-2">
                <button
                  type="submit"
                  disabled={busy || !code}
                  className={`btn ${mode === 'disable' ? 'btn-danger' : 'btn-primary'}`}
                >
                  {mode === 'disable' ? 'Turn off 2FA' : 'Get new codes'}
                </button>
                <button type="button" onClick={reset} className="btn btn-secondary">
                  Cancel
                </button>
              </div>
            </form>
          ) : (
            <div className="flex items-center gap-4">
              <button onClick={() => setMode('regenerate')} className="btn btn-secondary">
                New recovery codes
              </button>
              <button onClick={() => setMode('disable')} className="btn-link btn-link-danger text-sm">
                Turn off…
              </button>
            </div>
          )}
        </div>
      )}
    </Panel>
  );
}

const LOGIN_REASONS = {
  'bad-password': 'wrong password',
  'bad-totp': 'wrong 2FA code',
  'needs-2fa': 'password ok, waiting for 2FA',
  'totp-totp': 'with 2FA',
  'totp-recovery': 'with a recovery code',
};

// This device plus the most recent others; the rest behind "Show all".
const SESSIONS_SHOWN = 3;

function SessionsSection() {
  const [sessions, setSessions] = useKept('settings.sessions', null);
  const [events, setEvents] = useKept('settings.events', null);
  const [showAll, setShowAll] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(() => {
    listSessions()
      .then(setSessions)
      .catch(() => setSessions([]));
    loginEvents()
      .then(setEvents)
      .catch(() => setEvents([]));
  }, [setEvents, setSessions]);

  useEffect(() => {
    load();
  }, [load]);

  async function run(fn) {
    setBusy(true);
    setError('');
    try {
      await fn();
      load();
    } catch {
      setError('Couldn’t sign that session out.');
    } finally {
      setBusy(false);
    }
  }

  const others = (sessions || []).filter((s) => !s.current).length;

  return (
    <Panel
      title="Where you're signed in"
      description="Sign out a device you've lost or don't use any more."
      aside={
        others > 0 && (
          <button
            onClick={() => run(revokeOtherSessions)}
            disabled={busy}
            className="btn-link btn-link-danger text-xs"
          >
            Sign out all other devices
          </button>
        )
      }
    >
      {sessions === null ? (
        <p className="bp-loading">Loading…</p>
      ) : (
        <ul className="mb-3 divide-y divide-[var(--color-border)]">
          {(showAll ? sessions : sessions.slice(0, SESSIONS_SHOWN)).map((s) => (
            <li key={s.id} className="flex items-center justify-between gap-3 py-2 text-sm">
              <div>
                <div className="font-medium text-[var(--color-text-primary)]">
                  {device(s.user_agent)}
                  {s.current && (
                    <span className="ml-2 text-xs font-normal text-[var(--color-ok)]">this device</span>
                  )}
                </div>
                <div className="text-xs text-[var(--color-text-muted)]">
                  {s.ip || 'unknown address'} · signed in {clock(s.created_at)} · last seen{' '}
                  {ago(s.last_seen_at)}
                </div>
              </div>
              {!s.current && (
                <button
                  onClick={() => run(() => revokeSession(s.id))}
                  disabled={busy}
                  className="btn-link btn-link-danger text-xs"
                >
                  Sign out
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {sessions?.length > SESSIONS_SHOWN && (
        <div className="mb-3 text-xs">
          <button onClick={() => setShowAll((v) => !v)} className="btn-link">
            {showAll ? 'Show fewer' : `Show all ${sessions.length} sessions`}
          </button>
        </div>
      )}
      {error && <p className="mb-3 text-sm text-[var(--color-danger)]">{error}</p>}
      {events?.length > 0 && (
        <details className="text-sm">
          <summary className="cursor-pointer text-[var(--color-text-secondary)]">Recent sign-ins</summary>
          <ul className="mt-2 space-y-1 text-xs">
            {events.map((e, i) => (
              <li key={i} className="flex gap-3">
                <span className={`w-3 ${e.success ? 'text-[var(--color-ok)]' : 'text-[var(--color-danger)]'}`}>
                  {e.success ? '✓' : '✗'}
                </span>
                <span className="w-24 shrink-0 text-[var(--color-text-muted)]">{clock(e.at)}</span>
                <span className="text-[var(--color-text-secondary)]">
                  {device(e.user_agent)} · {e.ip || 'unknown address'}
                  {e.reason && LOGIN_REASONS[e.reason] && ` · ${LOGIN_REASONS[e.reason]}`}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </Panel>
  );
}

/**
 * API tokens for native apps (e.g. Capture, the phone app, which uploads scans to
 * the calendar and checks for its own updates). The raw token is shown once at creation — only its hash is
 * stored server-side — so we surface a copy button and a "save it now" warning.
 */
const PUSHABLE = typeof navigator !== 'undefined' && 'serviceWorker' in navigator && typeof window !== 'undefined' && 'PushManager' in window;

/** The browser's own push subscription, made with the stack's key if there isn't one. */
async function subscribeHere(key) {
  const registration = await navigator.serviceWorker.register('/sw.js');
  await navigator.serviceWorker.ready;
  const raw = Uint8Array.from(atob(key.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
  const existing = await registration.pushManager.getSubscription();
  return existing || registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: raw });
}

function NotificationsSection() {
  const [state, setState] = useKept('settings.notifications', null);
  const [here, setHere] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');

  const load = useCallback(() => {
    notifications().then(setState).catch(() => setError('Couldn’t load notifications.'));
  }, [setState]);

  useEffect(() => {
    load();
    if (PUSHABLE) {
      navigator.serviceWorker.getRegistration('/sw.js')
        .then((r) => r?.pushManager.getSubscription())
        .then((s) => setHere(s?.endpoint || null))
        .catch(() => {});
    }
  }, [load]);

  async function run(fn, failed) {
    setBusy(true);
    setError('');
    setNote('');
    try {
      await fn();
      load();
    } catch (e) {
      setError(e.body?.detail || failed);
    } finally {
      setBusy(false);
    }
  }

  const turnOn = () => run(async () => {
    if ((await Notification.requestPermission()) !== 'granted') throw new Error('denied');
    const s = await subscribeHere(state.key);
    await subscribePush(s.toJSON());
    setHere(s.endpoint);
  }, Notification.permission === 'denied'
    ? 'This browser blocks notifications from this site: allow them in its site settings.'
    : 'Couldn’t turn notifications on here.');

  const turnOff = (s) => run(async () => {
    if (s.endpoint === here) {
      const r = await navigator.serviceWorker.getRegistration('/sw.js');
      await (await r?.pushManager.getSubscription())?.unsubscribe();
      setHere(null);
    }
    await unsubscribePush(s.id);
  }, 'Couldn’t turn that browser off.');

  const test = () => run(async () => {
    const { reached } = await testPush();
    setNote(reached ? `Sent to ${reached} ${reached === 1 ? 'browser' : 'browsers'}.` : 'No browser took it.');
  }, 'Couldn’t send a test.');

  const subs = state?.subscriptions || [];
  const on = subs.some((s) => s.endpoint === here);

  return (
    <Panel
      title="Notifications"
      description="The apps notify only what can't wait: Situation's gravest breaking news and Hong Kong's warnings."
      aside={subs.length > 0 && <button onClick={test} disabled={busy} className="btn-link text-xs">Send a test</button>}
    >
      {state === null ? (
        !error && <p className="bp-loading">Loading…</p>
      ) : (
        <>
          {subs.length > 0 && (
            <ul className="mb-3 divide-y divide-[var(--color-border)]">
              {subs.map((s) => (
                <li key={s.id} className="flex items-center justify-between gap-3 py-2 text-sm">
                  <div>
                    <div className="font-medium text-[var(--color-text-primary)]">
                      {device(s.user_agent)}
                      {s.endpoint === here && <span className="ml-2 text-xs font-normal text-[var(--color-ok)]">this browser</span>}
                    </div>
                    <div className="text-xs text-[var(--color-text-muted)]">on since {clock(s.created_at)}</div>
                  </div>
                  <button onClick={() => turnOff(s)} disabled={busy} className="btn-link btn-link-danger text-xs">Turn off</button>
                </li>
              ))}
            </ul>
          )}
          {!PUSHABLE ? (
            <p className="mb-3 text-sm text-[var(--color-text-secondary)]">
              This browser can’t receive notifications. On an iPhone, add this site to the Home Screen and open it from there.
            </p>
          ) : !on && (
            <button onClick={turnOn} disabled={busy} className="btn btn-secondary mb-3">Turn on for this browser</button>
          )}
          {note && <p className="mb-3 text-sm text-[var(--color-text-secondary)]">{note}</p>}
          {state.sent.length > 0 && (
            <details className="text-sm">
              <summary className="cursor-pointer text-[var(--color-text-secondary)]">Recently sent</summary>
              <ul className="mt-2 space-y-1 text-xs">
                {state.sent.map((n, i) => (
                  <li key={i} className="flex gap-3">
                    <span className="w-24 shrink-0 text-[var(--color-text-muted)]">{clock(n.sent_at)}</span>
                    <span className="w-16 shrink-0 font-mono text-[var(--color-text-muted)]">{n.app}</span>
                    <span className="min-w-0 text-[var(--color-text-secondary)]">
                      {n.title}
                      {n.reached === 0 && <span className="text-[var(--color-text-muted)]"> · reached nobody</span>}
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
      {error && <p className="mt-3 text-sm text-[var(--color-danger)]">{error}</p>}
    </Panel>
  );
}

function ApiTokensSection() {
  const [tokens, setTokens] = useKept('settings.tokens', null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [newName, setNewName] = useState('');
  const [freshToken, setFreshToken] = useState(null); // shown once after creation
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    listApiTokens()
      .then(setTokens)
      .catch(() => setTokens([]));
  }, [setTokens]);

  async function onCreate(e) {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const { token } = await createApiToken(newName || 'API token');
      setFreshToken(token);
      setCopied(false);
      setNewName('');
      const fresh = await listApiTokens();
      setTokens(fresh);
    } catch {
      setError('Could not create token.');
    } finally {
      setBusy(false);
    }
  }

  async function onDelete(id) {
    if (!confirm('Revoke this token? Apps using it will stop working.')) return;
    setBusy(true);
    setError('');
    try {
      await deleteApiToken(id);
      const fresh = await listApiTokens();
      setTokens(fresh);
    } catch {
      setError('Could not revoke token.');
    } finally {
      setBusy(false);
    }
  }

  async function onCopy() {
    try {
      await navigator.clipboard.writeText(freshToken);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  return (
    <Panel
      title="API tokens"
      description="Let an app authenticate to your home stack without your password — for example, Capture on your phone uploading a scan to your calendar. Paste the token into the app once; revoke it here to cut access."
    >

      {freshToken && (
        <div className="mb-3 space-y-2 rounded-lg bg-[var(--color-warn-soft)] p-3">
          <p className="text-sm font-medium text-[var(--color-warn)]">
            Copy this token now — it won't be shown again.
          </p>
          <div className="flex items-center gap-2">
            <code className="flex-1 break-all rounded bg-[var(--color-bg-elevated)] p-2 font-mono text-xs text-[var(--color-text-primary)]">
              {freshToken}
            </code>
            <button onClick={onCopy} className="btn btn-secondary">
              {copied ? 'Copied' : 'Copy'}
            </button>
          </div>
          <button
            onClick={() => setFreshToken(null)}
            className="btn btn-secondary"
          >
            Done
          </button>
        </div>
      )}

      {tokens === null ? (
        <p className="bp-loading">Loading…</p>
      ) : tokens.length === 0 ? (
        <p className="mb-3 text-sm text-[var(--color-text-muted)]">No tokens yet.</p>
      ) : (
        <ul className="mb-3 divide-y divide-[var(--color-border)]">
          {tokens.map((t) => (
            <li
              key={t.id}
              className="flex items-center justify-between py-2 text-sm"
            >
              <div>
                <div className="font-medium text-[var(--color-text-primary)]">
                  {t.name}{' '}
                  <span className="font-mono text-xs text-[var(--color-text-muted)]">
                    {t.prefix}…
                  </span>
                </div>
                <div className="text-xs text-[var(--color-text-muted)]">
                  added {day(t.created_at)}
                  {t.last_used_at ? (
                    <> · last used {day(t.last_used_at)}</>
                  ) : (
                    <> · never used</>
                  )}
                </div>
              </div>
              <button
                onClick={() => onDelete(t.id)}
                disabled={busy}
                className="btn-link btn-link-danger text-xs"
              >
                Revoke
              </button>
            </li>
          ))}
        </ul>
      )}

      <form onSubmit={onCreate} className="flex items-end gap-2">
        <div className="flex-1">
          <label className="mb-1 block text-xs text-[var(--color-text-muted)]">
            Name for this app
          </label>
          <input
            value={newName}
            onInput={(e) => setNewName(e.target.value)}
            placeholder="Capture on my phone, …"
            className="input text-sm"
          />
        </div>
        <button type="submit" disabled={busy} className="btn btn-primary">
          Generate token
        </button>
      </form>
      {error && <p className="mt-3 text-sm text-[var(--color-danger)]">{error}</p>}
    </Panel>
  );
}
