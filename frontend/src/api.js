/** Same-origin API helpers (session cookie auth). */
import { answered } from './lib/answered';

// Fired when a request comes back 401: the session ended (expired, revoked
// from another device, or the password changed). AuthProvider listens and
// sends the user to sign in, so no page sits there showing stale data.
export const AUTH_EXPIRED = 'auth:expired';

/** Fetch with the session cookie, and note whether the dashboard answered: any reply but a
 * proxy's 5xx, which comes without the dashboard's JSON. */
async function call(path, options = {}) {
  let res;
  try {
    res = await fetch(path, { credentials: 'include', ...options });
  } catch (e) {
    answered(false);
    throw e;
  }
  answered(res.status < 500 || (res.headers.get('content-type') || '').includes('json'));
  return res;
}

export async function apiJson(path, options = {}) {
  const res = await call(path, options);
  if (res.status === 401) window.dispatchEvent(new Event(AUTH_EXPIRED));
  if (!res.ok) {
    const err = new Error(res.statusText || `HTTP ${res.status}`);
    err.status = res.status;
    try {
      err.body = await res.json();
    } catch {
      err.body = null;
    }
    throw err;
  }
  if (res.status === 204) return null;
  return res.json();
}

async function postForm(path, fields) {
  const body = new URLSearchParams(fields);
  const res = await call(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body,
  });
  if (!res.ok) {
    const err = new Error(`HTTP ${res.status}`);
    err.status = res.status;
    try {
      err.body = await res.json();
    } catch {
      err.body = null;
    }
    throw err;
  }
  return res.json();
}

/**
 * Submit the first-factor credentials. Returns `{ ok, username }` for users
 * without 2FA enrolled, or `{ ok, needs_2fa: true }` when the caller must
 * follow up with `verifyTotp(code)` before they're fully signed in.
 */
export async function login(username, password) {
  return postForm('/login', { username, password });
}

export async function logout() {
  return apiJson('/logout', { method: 'POST' });
}

export async function verifyTotp(code) {
  return postForm('/auth/totp/verify', { code });
}

export async function setupTotp() {
  return apiJson('/auth/totp/setup', { method: 'POST' });
}

export async function enableTotp(code) {
  return postForm('/auth/totp/enable', { code });
}

export async function disableTotp(code) {
  return postForm('/auth/totp/disable', { code });
}

// ---------- API tokens (for native apps, e.g. Capture) ----------

export async function listApiTokens() {
  return apiJson('/auth/tokens');
}

/** Returns `{ ok, token }` — the raw token, shown to the user exactly once. */
export async function createApiToken(name) {
  return postForm('/auth/tokens', { name });
}

export async function deleteApiToken(id) {
  return apiJson(`/auth/tokens/${id}`, { method: 'DELETE' });
}

// ---------- Notifications ----------

/** `{ sent, checked }`: the latest sent, and when this person's phone last collected them. */
export async function notifications() {
  return apiJson('/notify');
}

export async function testNotification() {
  return apiJson('/notify/test', { method: 'POST' });
}

// ---------- User management (admin) ----------

export async function listUsers() {
  return apiJson('/users');
}

export async function createUser({ username, password, display_name, is_admin }) {
  return postForm('/users', {
    username,
    password,
    display_name: display_name || '',
    is_admin: is_admin ? 'true' : 'false',
  });
}

export async function setUserPassword(id, password) {
  return postForm(`/users/${id}/password`, { password });
}

export async function setUserAdmin(id, isAdmin) {
  return postForm(`/users/${id}/admin`, { is_admin: isAdmin ? 'true' : 'false' });
}

export async function resetUser2fa(id) {
  return apiJson(`/users/${id}/reset-2fa`, { method: 'POST' });
}

export async function deleteUser(id) {
  return apiJson(`/users/${id}`, { method: 'DELETE' });
}

// ---------- Your own account ----------

export async function changePassword(currentPassword, newPassword, signOutOthers) {
  return postForm('/me/password', {
    current_password: currentPassword,
    new_password: newPassword,
    sign_out_others: signOutOthers ? 'true' : 'false',
  });
}

export async function listSessions() {
  return apiJson('/auth/sessions');
}

export async function revokeSession(id) {
  return apiJson(`/auth/sessions/${id}`, { method: 'DELETE' });
}

export async function revokeOtherSessions() {
  return apiJson('/auth/sessions/revoke-others', { method: 'POST' });
}

export async function loginEvents() {
  return apiJson('/auth/login-events');
}

export async function regenerateRecoveryCodes(code) {
  return postForm('/auth/totp/recovery-codes', { code });
}

// ---------- Monitor ----------

/** Uptime strips: `days=1` → 24 hourly buckets, else one per local day. */
export async function uptime(days) {
  const tz = -new Date().getTimezoneOffset();
  return apiJson(`/uptime?days=${days}&tz=${tz}`);
}

export async function containerAction(id, verb) {
  return apiJson(`/containers/${id}/${verb}`, { method: 'POST' });
}

export async function containerLogs(id, tail = 200) {
  return apiJson(`/containers/${id}/logs?tail=${tail}`);
}

/** The devices that report themselves (the Pi is read directly). */
export async function listDevices() {
  return apiJson('/devices');
}

/** Returns `{ id, name, key }`: the key is shown to the user exactly once. */
export async function addDevice(name) {
  return apiJson('/devices', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  });
}

export async function removeDevice(id) {
  return apiJson(`/devices/${id}`, { method: 'DELETE' });
}

const onDevice = (id, app, verb) => `/devices/${id}/apps/${encodeURIComponent(app)}/${verb}`;

/** Asks a device to restart or deploy one of its apps; answers once it has. */
export async function deviceAction(id, app, verb) {
  return apiJson(onDevice(id, app, verb), { method: 'POST' });
}

export async function deviceLogs(id, app) {
  return apiJson(onDevice(id, app, 'logs'));
}

/** The models' calls and tokens per local day, with Claude's prices. */
export async function modelUsage(days) {
  const tz = -new Date().getTimezoneOffset();
  return apiJson(`/models/usage?days=${days}&tz=${tz}`);
}

// ---------- Backups (admin) ----------

export async function backupStatus() {
  return apiJson('/backups/status');
}

// ---------- Deploy tab (admin) ----------

export async function deployApps() {
  return apiJson('/deploy/apps');
}

/** Each app's latest commit on GitHub (slow: it asks GitHub; deployApps doesn't). */
export async function deployLatest() {
  return apiJson('/deploy/apps/latest');
}

export async function deployRepos() {
  return apiJson('/deploy/repos');
}

export async function checkRepo(name) {
  return apiJson(`/deploy/repos/${encodeURIComponent(name)}/check`);
}

export async function addApp(name) {
  return apiJson('/deploy/apps', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  });
}

export async function deployNow(name) {
  return apiJson(`/deploy/apps/${encodeURIComponent(name)}/deploy`, { method: 'POST' });
}

export async function removeApp(name) {
  return apiJson(`/deploy/apps/${encodeURIComponent(name)}`, { method: 'DELETE' });
}

export async function deployLog(name, tail = 300) {
  return apiJson(`/deploy/apps/${encodeURIComponent(name)}/log?tail=${tail}`);
}

// ---------- Phone apps (Services; see src/routes/phone_apps.rs) ----------

export async function phoneApps() {
  return apiJson('/phone-apps');
}
