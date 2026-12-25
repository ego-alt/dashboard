import { focus } from '../lib/focus';
import { useEffect, useState } from 'preact/hooks';
import { navigate, useAddress } from '../lib/router.jsx';
import { login, verifyTotp } from '../api';
import { useAuth } from '../auth.jsx';

// Only same-origin paths: "//evil.example" and "/\\evil.example" are
// protocol-relative URLs to another host.
function safeNext(raw) {
  if (!raw || !raw.startsWith('/') || raw.startsWith('//') || raw.startsWith('/\\')) {
    return '/';
  }
  return raw;
}

export default function LoginPage({ pages }) {
  const { user, refresh } = useAuth();
  const { searchParams } = useAddress();
  const [stage, setStage] = useState('credentials'); // 'credentials' | 'totp'
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const next = safeNext(searchParams.get('next'));

  // Signed in, now or already: on to where they were going. An address that isn't one of
  // these pages (/calendar/, /oauth/consent) is another app's, which needs a full load.
  useEffect(() => {
    if (!user) return;
    if (next.split(/[?#]/)[0] in pages) navigate(next, { replace: true });
    else window.location.replace(next);
  }, [user, next, pages]);

  if (user) return null;

  async function onCredentialsSubmit(e) {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const result = await login(username, password);
      if (result.needs_2fa) {
        setStage('totp');
        setBusy(false);
        return;
      }
      await refresh(); // sets `user`, and the effect above moves on
    } catch (err) {
      setError(
        err.status === 401
          ? 'Invalid username or password.'
          : err.status === 429
            ? 'Too many attempts. Try again in a minute.'
            : 'Something went wrong. Try again.',
      );
      setBusy(false);
    }
  }

  async function onTotpSubmit(e) {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      await verifyTotp(code);
      await refresh(); // sets `user`, and the effect above moves on
    } catch (err) {
      if (err.status === 401 && err.body?.detail === 'no pending session') {
        // The password step only holds for 5 minutes.
        backToCredentials('That took more than 5 minutes. Sign in again.');
      } else {
        setError(
          err.status === 401
            ? 'Wrong code. Try again, or use a recovery code.'
            : 'Something went wrong. Try again.',
        );
      }
      setBusy(false);
    }
  }

  function backToCredentials(message = '') {
    setStage('credentials');
    setPassword('');
    setCode('');
    setError(message);
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-[var(--color-bg-inset)] px-4">
      <div className="w-full max-w-sm bp-card p-6">
        <h1 className="mb-1 text-xl font-semibold text-[var(--color-text-primary)]">Home</h1>
        <p className="mb-6 text-sm text-[var(--color-text-muted)]">
          {stage === 'credentials'
            ? 'Sign in to continue.'
            : 'Enter the 6-digit code from your authenticator app, or a recovery code.'}
        </p>

        {stage === 'credentials' && (
          <form onSubmit={onCredentialsSubmit} className="space-y-4">
            <div>
              <label className="mb-1 block text-sm font-medium text-[var(--color-text-secondary)]">
                Username
              </label>
              <input
                ref={focus}
                autoComplete="username"
                value={username}
                onInput={(e) => setUsername(e.target.value)}
                className="input"
              />
            </div>
            <div>
              <label className="mb-1 block text-sm font-medium text-[var(--color-text-secondary)]">
                Password
              </label>
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onInput={(e) => setPassword(e.target.value)}
                className="input"
              />
            </div>
            {error && <p className="text-sm text-[var(--color-danger)]">{error}</p>}
            <button
              type="submit"
              disabled={busy || !username || !password}
              className="btn btn-primary"
            >
              {busy ? 'Signing in…' : 'Sign in'}
            </button>
          </form>
        )}

        {stage === 'totp' && (
          <form onSubmit={onTotpSubmit} className="space-y-4">
            <div>
              <label className="mb-1 block text-sm font-medium text-[var(--color-text-secondary)]">
                Code
              </label>
              <input
                ref={focus}
                autoComplete="one-time-code"
                inputMode="numeric"
                value={code}
                onInput={(e) => setCode(e.target.value)}
                className="input font-mono"
                placeholder="123456"
              />
            </div>
            {error && <p className="text-sm text-[var(--color-danger)]">{error}</p>}
            <div className="flex flex-wrap gap-2">
              <button
                type="submit"
                disabled={busy || !code}
                className="btn btn-primary"
              >
                {busy ? 'Verifying…' : 'Verify'}
              </button>
              <button
                type="button"
                onClick={() => backToCredentials()}
                className="btn btn-secondary"
              >
                Use a different account
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
