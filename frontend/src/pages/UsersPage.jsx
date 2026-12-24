import { focus } from '../lib/focus';
import { useCallback, useEffect, useState } from 'preact/hooks';
import { clock, sentence } from '../lib/format';
import {
  listUsers,
  createUser,
  setUserPassword,
  setUserAdmin,
  resetUser2fa,
  deleteUser,
} from '../api';
import { useAuth } from '../auth.jsx';
import PageHeader from '../components/PageHeader.jsx';
import Loading from '../components/Loading.jsx';
import Notice from '../components/Notice.jsx';
import Panel from '../components/Panel.jsx';
import Problem from '../components/Problem.jsx';

const BLANK = { username: '', display_name: '', password: '', is_admin: false };

// 18 characters from an unambiguous alphabet (~100 bits), for "Generate".
const ALPHABET = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789';
function generatePassword(n = 18) {
  const bytes = crypto.getRandomValues(new Uint8Array(n));
  return Array.from(bytes, (b) => ALPHABET[b % ALPHABET.length]).join('');
}

/** A password for someone else: typed, or made up and shown so you can pass it on. */
function NewPassword({ value, onInput, ...rest }) {
  const [show, setShow] = useState(false);
  return (
    <span className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <input
        type={show ? 'text' : 'password'}
        autoComplete="new-password"
        aria-label="Password"
        placeholder="8+ characters"
        value={value}
        onInput={(e) => onInput(e.target.value)}
        className="input min-w-44 flex-1 font-mono"
        {...rest}
      />
      <button
        type="button"
        onClick={() => {
          onInput(generatePassword());
          setShow(true);
        }}
        className="btn btn-secondary text-sm"
      >
        Generate
      </button>
      <label className="flex items-center gap-2 text-sm text-[var(--color-text-secondary)]">
        <input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} />
        Show
      </label>
    </span>
  );
}

/** Inline "set a new password" form for one user. */
function PasswordForm({ user, onDone, onCancel }) {
  const [pw, setPw] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const name = user.display_name || user.username;

  async function onSubmit(e) {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const r = await setUserPassword(user.id, pw);
      const ended = r?.sessions_ended || 0;
      onDone(
        `${name}'s password is set${
          ended ? `, and ${ended} ${ended === 1 ? 'session was' : 'sessions were'} signed out` : ''
        }. Share it with them privately.`,
      );
    } catch (err) {
      setError(sentence(err.body?.detail, 'Couldn\u2019t set the password.'));
      setBusy(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="max-w-xl space-y-2 whitespace-normal text-left">
      <p className="text-sm text-[var(--color-text-secondary)]">
        New password for {name}. Setting it signs them out everywhere.
      </p>
      <NewPassword value={pw} onInput={setPw} ref={focus} />
      <div className="flex gap-2">
        <button type="submit" disabled={busy || pw.length < 8} className="btn btn-primary text-sm">
          {busy ? 'Saving…' : 'Set password'}
        </button>
        <button type="button" onClick={onCancel} className="btn btn-secondary text-sm">
          Cancel
        </button>
      </div>
      {error && <p role="alert" className="text-sm text-[var(--color-danger)]">{error}</p>}
    </form>
  );
}

export default function UsersPage() {
  const { user: me } = useAuth();
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [form, setForm] = useState(BLANK);
  const [adding, setAdding] = useState(false);
  const [creating, setCreating] = useState(false);
  const [addError, setAddError] = useState('');
  const [editingPw, setEditingPw] = useState(null); // user id
  const [notice, setNotice] = useState(null);
  const dismiss = useCallback(() => setNotice(null), []);

  const load = useCallback(async () => {
    try {
      setUsers(await listUsers());
      setError('');
    } catch (err) {
      setError(sentence(err.body?.detail, 'Couldn\u2019t load users.'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  function closeAdd() {
    setAdding(false);
    setForm(BLANK);
    setAddError('');
  }

  const failed = (err, fallback) => setNotice({ text: sentence(err.body?.detail, fallback), bad: true });

  async function onCreate(e) {
    e.preventDefault();
    setCreating(true);
    setAddError('');
    try {
      await createUser(form);
      setNotice({ text: `${form.display_name || form.username} can sign in now. Share the password with them privately.` });
      closeAdd();
      await load();
    } catch (err) {
      setAddError(sentence(err.body?.detail, 'Couldn\u2019t add the user.'));
    } finally {
      setCreating(false);
    }
  }

  async function setRole(u, isAdmin, { undoable = true } = {}) {
    const name = u.display_name || u.username;
    try {
      await setUserAdmin(u.id, isAdmin);
      await load();
      setNotice(
        undoable
          ? {
              text: isAdmin ? `${name} is now an admin.` : `${name} is no longer an admin.`,
              undo: () => setRole(u, !isAdmin, { undoable: false }),
            }
          : { text: `Undone: ${name} is ${isAdmin ? 'an admin again' : 'no longer an admin'}.` },
      );
    } catch (err) {
      failed(err, 'Couldn’t change the role.');
    }
  }

  function toggleAdmin(u) {
    const name = u.display_name || u.username;
    if (
      !u.is_admin &&
      !window.confirm(
        `Make ${name} an admin? They'll be able to stop containers, read logs and manage users.`,
      )
    )
      return;
    setRole(u, !u.is_admin);
  }

  async function reset2fa(u) {
    if (
      !window.confirm(
        `Reset 2FA for ${u.display_name || u.username}? They'll sign in with only their password until they set it up again.`,
      )
    ) {
      return;
    }
    try {
      await resetUser2fa(u.id);
      setNotice({ text: `${u.display_name || u.username} signs in with only a password now.` });
      await load();
    } catch (err) {
      failed(err, 'Couldn’t reset 2FA.');
    }
  }

  async function remove(u) {
    if (
      !window.confirm(
        `Delete "${u.username}"? Removes their account, sessions and API tokens. This cannot be undone.`,
      )
    ) {
      return;
    }
    try {
      await deleteUser(u.id);
      setNotice({ text: `${u.display_name || u.username} is deleted.` });
      await load();
    } catch (err) {
      failed(err, 'Couldn’t delete the user.');
    }
  }

  if (loading)
    return (
      <PageHeader title="Users">
        <Loading className="bp-card mt-4 px-4" />
      </PageHeader>
    );

  const rowProps = {
    me,
    editingPw,
    setEditingPw,
    setNotice,
    toggleAdmin,
    reset2fa,
    remove,
  };

  const field = 'block text-sm text-[var(--color-text-secondary)]';

  return (
    <div>
      <PageHeader
        title="Users"
        aside={!adding && <button className="btn btn-primary" onClick={() => setAdding(true)}>Add a user</button>}
      />

      {adding && (
        <Panel
          title="Add a user"
          description="Everyone who signs in can open the services. Admins can also stop apps, read logs, deploy and manage users."
          aside={<button className="btn-link" onClick={closeAdd}>Cancel</button>}
          className="mb-6"
        >
          <form onSubmit={onCreate} className="grid gap-4 sm:grid-cols-2">
            <label className={field}>
              Username
              <input
                required
                ref={focus}
                autoComplete="off"
                autoCapitalize="none"
                value={form.username}
                onInput={(e) => setForm({ ...form, username: e.target.value })}
                className="input mt-1"
              />
            </label>
            <label className={field}>
              Display name (optional)
              <input
                value={form.display_name}
                onInput={(e) => setForm({ ...form, display_name: e.target.value })}
                className="input mt-1"
              />
            </label>
            <div className={`${field} space-y-1`}>
              Password
              <NewPassword required minLength={8} value={form.password} onInput={(password) => setForm((f) => ({ ...f, password }))} />
            </div>
            <div className="flex items-end justify-between gap-4">
              <label className="flex items-center gap-2 text-sm text-[var(--color-text-secondary)]">
                <input type="checkbox" checked={form.is_admin} onChange={(e) => setForm({ ...form, is_admin: e.target.checked })} />
                Admin
              </label>
              <button type="submit" disabled={creating} className="btn btn-primary text-sm">
                {creating ? 'Adding…' : 'Add'}
              </button>
            </div>
            {addError && <p role="alert" className="text-sm text-[var(--color-danger)] sm:col-span-2">{addError}</p>}
          </form>
        </Panel>
      )}

      {error && <Problem onRetry={load} className="mb-3">{error}</Problem>}
      <Notice notice={notice} onClose={dismiss} />

      <Panel flush>
        {/* Desktop table. */}
        <table className="hidden min-w-full text-sm sm:table">
          <thead className="bg-[var(--color-bg-inset)] text-left text-[var(--color-text-muted)]">
            <tr>
              <th className="px-4 py-2 font-medium">Username</th>
              <th className="px-4 py-2 font-medium">Name</th>
              <th className="px-4 py-2 font-medium">Admin</th>
              <th className="px-4 py-2 font-medium">2FA</th>
              <th className="px-4 py-2 font-medium">Last sign-in</th>
              <th className="px-4 py-2"></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--color-border)]">
            {users.map((u) => (
              <UserRow key={u.id} u={u} {...rowProps} />
            ))}
          </tbody>
        </table>

        {/* Phone cards. */}
        <ul className="divide-y divide-[var(--color-border)] sm:hidden">
          {users.map((u) => {
            const self = u.id === me?.id;
            return (
              <li key={u.id} className="space-y-2 px-4 py-3 text-sm">
                <div className="flex items-baseline gap-2">
                  <span className="font-medium text-[var(--color-text-primary)]">
                    {u.display_name || u.username}
                  </span>
                  <span className="text-xs text-[var(--color-text-muted)]">
                    @{u.username}
                    {self && ' · you'}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--color-text-muted)]">
                  <AdminToggle u={u} self={self} onToggle={toggleAdmin} label />
                  <span>2FA {u.totp_enabled ? 'on' : 'off'}</span>
                  <span>last sign-in {u.last_login_at ? clock(u.last_login_at) : 'never'}</span>
                </div>
                {editingPw === u.id ? (
                  <PasswordForm
                    user={u}
                    onDone={(text) => {
                      setEditingPw(null);
                      setNotice({ text });
                    }}
                    onCancel={() => setEditingPw(null)}
                  />
                ) : (
                  <RowActions u={u} self={self} {...rowProps} />
                )}
              </li>
            );
          })}
        </ul>

        {users.length === 0 && !error && (
          <p className="px-4 py-6 text-center text-[var(--color-text-muted)]">No users</p>
        )}
      </Panel>
    </div>
  );
}

function AdminToggle({ u, self, onToggle, label = false }) {
  return (
    <label className="flex items-center gap-2">
      <input
        type="checkbox"
        checked={u.is_admin}
        disabled={self}
        onChange={() => onToggle(u)}
        aria-label={`${u.username} is an admin`}
        title={self ? "You can't change your own role" : u.is_admin ? 'Remove admin' : 'Make admin'}
        className="disabled:opacity-40"
      />
      {label && 'admin'}
    </label>
  );
}

function RowActions({ u, self, setEditingPw, reset2fa, remove }) {
  return (
    <span className="flex items-center gap-3 sm:justify-end">
      <button onClick={() => setEditingPw(u.id)} className="btn-link text-xs">
        Set password
      </button>
      {u.totp_enabled && (
        <button onClick={() => reset2fa(u)} className="btn-link text-xs">
          Reset 2FA
        </button>
      )}
      {!self && (
        <button onClick={() => remove(u)} className="btn-link btn-link-danger text-xs">
          Delete
        </button>
      )}
    </span>
  );
}

function UserRow({ u, me, editingPw, setEditingPw, setNotice, toggleAdmin, reset2fa, remove }) {
  const self = u.id === me?.id;
  return (
    <>
      <tr className="hover:bg-[var(--color-highlight-soft)]">
        <td className="px-4 py-2 text-[var(--color-text-secondary)]">
          @{u.username}
          {self && <span className="text-xs text-[var(--color-text-muted)]"> · you</span>}
        </td>
        <td className="px-4 py-2 text-[var(--color-text-primary)]">
          {u.display_name || <span className="text-[var(--color-text-muted)]">—</span>}
        </td>
        <td className="px-4 py-2">
          <AdminToggle u={u} self={self} onToggle={toggleAdmin} />
        </td>
        <td className="px-4 py-2 text-[var(--color-text-secondary)]">{u.totp_enabled ? 'on' : 'off'}</td>
        <td className="px-4 py-2 text-[var(--color-text-muted)]">
          {u.last_login_at ? clock(u.last_login_at) : 'never'}
        </td>
        <td className="whitespace-nowrap px-4 py-2 text-right">
          <RowActions u={u} self={self} setEditingPw={setEditingPw} reset2fa={reset2fa} remove={remove} />
        </td>
      </tr>
      {editingPw === u.id && (
        <tr className="bg-[var(--color-bg-inset)]">
          <td colSpan={6} className="px-4 py-3">
            <PasswordForm
              user={u}
              onDone={(text) => {
                setEditingPw(null);
                setNotice({ text });
              }}
              onCancel={() => setEditingPw(null)}
            />
          </td>
        </tr>
      )}
    </>
  );
}
