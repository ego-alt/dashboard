import { focus } from '../lib/focus';
import { useCallback, useEffect, useState } from 'preact/hooks';
import { useAuth } from '../auth.jsx';
import CopyButton from '../components/CopyButton.jsx';
import Icon from '../components/Icon.jsx';
import Loading from '../components/Loading.jsx';
import Notice from '../components/Notice.jsx';
import PageHeader from '../components/PageHeader.jsx';
import Panel from '../components/Panel.jsx';
import Problem from '../components/Problem.jsx';
import { ago, clock, day, device } from '../lib/format';
import {
  changePassword,
  createApiToken,
  deleteApiToken,
  disableTotp,
  enableTotp,
  listApiTokens,
  listSessions,
  loginEvents,
  regenerateRecoveryCodes,
  revokeOtherSessions,
  revokeSession,
  setupTotp,
} from '../api';

function RecoveryCodes({ codes, onDone }) {
  const text = codes.join('\n');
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
      <ul className="grid grid-cols-2 gap-2 rounded border border-[var(--color-warn)]/50 bg-[var(--color-bg-inset)] p-3 font-mono text-sm text-[var(--color-warn)]">
        {codes.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-2">
        <CopyButton text={text} />
        <button onClick={download} className="btn btn-secondary text-sm">
          Download .txt
        </button>
        <button onClick={onDone} className="btn btn-primary text-sm">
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
      <PageHeader title="Settings" />
      <div className="grid gap-4 xl:grid-cols-2 xl:items-start">
        <div className="space-y-4">
          <PasswordSection />
          <TwoFactorSection />
        </div>
        <div className="space-y-4">
          <SessionsSection />
          <ApiTokensSection />
        </div>
      </div>
    </div>
  );
}

// Fields share the row's spare width, like the Users add form.
const FIELD = 'flex w-full min-w-0 flex-col text-sm text-[var(--color-text-secondary)] sm:min-w-52 sm:flex-1';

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
        <span className="flex flex-wrap items-center gap-x-4 text-sm text-[var(--color-text-secondary)]">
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
          className="btn btn-primary w-full text-sm sm:w-auto"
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
          className={`rounded px-2 py-0.5 text-xs ${
            user?.totp_enabled
              ? 'bg-[var(--color-ok)]/10 text-[var(--color-ok)]'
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
            Signing in then also asks for a 6-digit code from an app on your phone, such as
            1Password, Bitwarden or Google Authenticator.
          </p>
          <button onClick={onStartSetup} disabled={busy} className="btn btn-primary text-sm">
            Set up 2FA
          </button>
          {error && <p className="mt-2 text-sm text-[var(--color-danger)]">{error}</p>}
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
            <summary className="cursor-pointer">Can’t scan it? Type this in instead</summary>
            <code className="mt-2 block break-all rounded bg-[var(--color-bg-inset)] p-2 font-mono text-xs">
              {enrollment.secret}
            </code>
          </details>
          <form onSubmit={onConfirmEnable} className="space-y-3">
            <input
              ref={focus}
              aria-label="6-digit code"
              autoComplete="one-time-code"
              inputMode="numeric"
              value={code}
              onInput={(e) => setCode(e.target.value)}
              placeholder="123456"
              className="input font-mono"
            />
            {error && <p className="text-sm text-[var(--color-danger)]">{error}</p>}
            <button type="submit" disabled={busy || !code} className="btn btn-primary text-sm">
              {busy ? 'Verifying…' : 'Turn on'}
            </button>
            <button
              type="button"
              onClick={() => {
                setEnrollment(null);
                reset();
              }}
              className="btn btn-secondary ml-2 text-sm"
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
                aria-label="6-digit code"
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
                  className={`btn text-sm ${mode === 'disable' ? 'btn-danger' : 'btn-primary'}`}
                >
                  {mode === 'disable' ? 'Turn off 2FA' : 'Get new codes'}
                </button>
                <button type="button" onClick={reset} className="btn btn-secondary text-sm">
                  Cancel
                </button>
              </div>
            </form>
          ) : (
            <div className="flex items-center gap-4">
              <button onClick={() => setMode('regenerate')} className="btn btn-secondary text-sm">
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
  const [sessions, setSessions] = useState(null);
  const [events, setEvents] = useState(null);
  const [showAll, setShowAll] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [notice, setNotice] = useState(null);
  const dismiss = useCallback(() => setNotice(null), []);

  const load = useCallback(() => {
    setFailed(false);
    listSessions()
      .then(setSessions)
      .catch(() => setFailed(true));
    loginEvents()
      .then(setEvents)
      .catch(() => setEvents([]));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function run(fn, text) {
    setBusy(true);
    try {
      await fn();
      setNotice({ text });
      load();
    } catch {
      setNotice({ text: 'Couldn’t sign that out. Try again.', bad: true });
    } finally {
      setBusy(false);
    }
  }

  const others = (sessions || []).filter((s) => !s.current).length;

  return (
    <Panel
      title="Your devices"
      description="Where you’re signed in. Sign out any you’ve lost or don’t use."
      aside={
        others > 0 && (
          <button
            onClick={() =>
              window.confirm('Sign out everywhere except this device?') && run(revokeOtherSessions, 'Signed out everywhere else.')
            }
            disabled={busy}
            className="btn-link btn-link-danger text-xs"
          >
            Sign out all others
          </button>
        )
      }
    >
      <Notice notice={notice} onClose={dismiss} />
      {failed ? (
        <Problem onRetry={load}>Couldn’t load your devices.</Problem>
      ) : sessions === null ? (
        <Loading rows={2} className="mb-3" />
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
                  onClick={() => run(() => revokeSession(s.id), `${device(s.user_agent)} is signed out.`)}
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
      {events?.length > 0 && (
        <details className="text-sm">
          <summary className="cursor-pointer text-[var(--color-text-secondary)]">Recent sign-ins</summary>
          <ul className="mt-2 space-y-1 text-xs">
            {events.map((e, i) => (
              <li key={i} className="flex gap-3">
                <span className={`w-4 ${e.success ? 'text-[var(--color-ok)]' : 'text-[var(--color-danger)]'}`}>
                  <Icon name={e.success ? 'check' : 'close'} />
                </span>
                <span className="w-20 shrink-0 text-[var(--color-text-muted)]">{clock(e.at)}</span>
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
function ApiTokensSection() {
  const [tokens, setTokens] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [newName, setNewName] = useState('');
  const [freshToken, setFreshToken] = useState(null); // shown once after creation
  const [failed, setFailed] = useState(false);

  const load = useCallback(() => {
    setFailed(false);
    listApiTokens()
      .then(setTokens)
      .catch(() => setFailed(true));
  }, []);
  useEffect(load, [load]);

  async function onCreate(e) {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const { token } = await createApiToken(newName || 'API token');
      setFreshToken(token);
      setNewName('');
      const fresh = await listApiTokens();
      setTokens(fresh);
    } catch {
      setError('Couldn’t make the token. Try again.');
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
      setError('Couldn’t revoke the token. Try again.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Panel
      title="API tokens"
      description="A token lets an app in without your password: Capture on your phone, for example, adding a scan to your calendar. Paste it into the app once. Revoke it here and the app is locked out."
    >

      {freshToken && (
        <div className="mb-3 space-y-2 rounded border border-[var(--color-warn)]/50 bg-[var(--color-bg-inset)] p-3">
          <p className="text-sm font-medium text-[var(--color-warn)]">
            Copy this token now. It won’t be shown again.
          </p>
          <div className="flex items-center gap-2">
            <code className="flex-1 break-all rounded bg-[var(--color-bg-elevated)] p-2 font-mono text-xs text-[var(--color-text-primary)]">
              {freshToken}
            </code>
            <CopyButton text={freshToken} />
          </div>
          <button
            onClick={() => setFreshToken(null)}
            className="btn btn-secondary text-sm"
          >
            Done
          </button>
        </div>
      )}

      {failed ? (
        <Problem onRetry={load} className="mb-3">Couldn’t load your tokens.</Problem>
      ) : tokens === null ? (
        <Loading rows={2} className="mb-3" />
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

      <form onSubmit={onCreate} className="flex flex-wrap items-end gap-3">
        <label className="min-w-48 flex-1 text-sm text-[var(--color-text-secondary)]">
          Name for this app
          <input value={newName} onInput={(e) => setNewName(e.target.value)} placeholder="Capture on my phone" className="input mt-1" />
        </label>
        <button type="submit" disabled={busy} className="btn btn-primary text-sm">
          Make a token
        </button>
      </form>
      {error && <p className="mt-2 text-sm text-[var(--color-danger)]">{error}</p>}
    </Panel>
  );
}
