import { createContext } from 'preact';
import { useCallback, useContext, useEffect, useState } from 'preact/hooks';
import { AUTH_EXPIRED, apiJson, logout as apiLogout } from './api';

const AuthCtx = createContext(null);

export function AuthProvider({ children }) {
  // undefined = not yet resolved, null = anonymous, object = logged in.
  const [user, setUser] = useState(undefined);
  const [expired, setExpired] = useState(false);

  // Re-reads /me while keeping the current user on screen: only the very
  // first load shows "Loading…". (Blanking the user here used to unmount the
  // whole page, which threw away the 2FA recovery codes before they showed.)
  const refresh = useCallback(
    () =>
      apiJson('/me')
        .then((u) => {
          setUser(u);
          setExpired(false);
        })
        .catch(() => setUser(null)),
    [],
  );

  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => {
    const onExpired = () => {
      if (!user) return;
      setUser(null);
      setExpired(true);
    };
    window.addEventListener(AUTH_EXPIRED, onExpired);
    return () => window.removeEventListener(AUTH_EXPIRED, onExpired);
  }, [user]);

  const logout = useCallback(async () => {
    await apiLogout();
    setUser(null);
  }, []);

  return (
    <AuthCtx.Provider value={{ user, expired, refresh, logout }}>
      {children}
    </AuthCtx.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthCtx);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
