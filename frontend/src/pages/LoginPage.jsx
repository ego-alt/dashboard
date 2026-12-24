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
  const { user, expired, refresh } = useAuth();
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
          ? 'Wrong username or password.'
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
      <div className="w-full max-w-sm bp-card p-6 sm:p-8">
        <h1 className="mb-1 text-xl font-semibold text-[var(--color-text-primary)]">Home</h1>
        <p className={`mb-6 text-sm ${expired ? 'text-amber-300' : 'text-[var(--color-text-secondary)]'}`}>
          {stage === 'credentials'
            ? expired
              ? 'Your session ended. Sign in again to carry on where you were.'
              : 'Sign in to open your services.'
            : 'Enter the 6-digit code from your authenticator app, or a recovery code.'}
        </p>

        {stage === 'credentials' && (
          <form onSubmit={onCredentialsSubmit} className="space-y-4">
            <label className="block text-sm font-medium text-[var(--color-text-secondary)]">
              Username
              <input
                ref={focus}
                autoComplete="username"
                autoCapitalize="none"
                value={username}
                onInput={(e) => setUsername(e.target.value)}
                className="input mt-1 font-normal"
              />
            </label>
            <label className="block text-sm font-medium text-[var(--color-text-secondary)]">
              Password
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onInput={(e) => setPassword(e.target.value)}
                className="input mt-1 font-normal"
              />
            </label>
            {error && <p role="alert" className="text-sm text-[var(--color-danger)]">{error}</p>}
            <button
              type="submit"
              disabled={busy || !username || !password}
              className="btn btn-primary w-full"
            >
              {busy ? 'Signing in…' : 'Sign in'}
            </button>
          </form>
        )}

        {stage === 'totp' && (
          <form onSubmit={onTotpSubmit} className="space-y-4">
            <label className="block text-sm font-medium text-[var(--color-text-secondary)]">
              Code
              <input
                ref={focus}
                autoComplete="one-time-code"
                inputMode="numeric"
                value={code}
                onInput={(e) => setCode(e.target.value)}
                className="input mt-1 font-normal font-mono"
                placeholder="123456"
              />
            </label>
            {error && <p role="alert" className="text-sm text-[var(--color-danger)]">{error}</p>}
            <button
              type="submit"
              disabled={busy || !code}
              className="btn btn-primary w-full"
            >
              {busy ? 'Verifying…' : 'Verify'}
            </button>
            <button
              type="button"
              onClick={() => backToCredentials()}
              className="btn btn-secondary w-full text-sm"
            >
              Use a different account
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
