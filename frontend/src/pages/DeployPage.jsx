import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { addApp, checkRepo, deployApps, deployLatest, deployLog, deployNow, deployRepos, deviceAction, deviceLogs, listDevices, removeApp } from '../api';
import LogsDrawer from '../components/LogsDrawer.jsx';
import Panel from '../components/Panel.jsx';
import { ago } from '../lib/format';
import { useFreshness, usePoll } from '../lib/usePoll';
import AddTile from '../components/AddTile.jsx';
import PageBar from '../components/PageBar.jsx';
import { useKept } from '../lib/useKept';

const short = (sha) => (sha ? sha.slice(0, 7) : '');

const TONE = {
  quiet: 'text-[var(--color-text-muted)]',
  info: 'text-[var(--color-text-secondary)]',
  busy: 'text-[var(--color-accent)]',
  warn: 'text-[var(--color-warn)]',
  bad: 'text-[var(--color-danger)]',
};

// The deploy script's recorded states (see record in scripts/deploy.sh), for
// the commit each one names.
const PI = {
  'waiting-for-ci': { text: 'New commit: CI running', tone: TONE.info },
  'no-ci': { text: 'New commit has no CI run, so it won’t deploy', tone: TONE.warn },
  'ci-failed': { text: 'New commit failed CI', tone: TONE.bad },
  deploying: { text: 'Deploying', tone: TONE.busy },
  failed: { text: 'Didn’t start: fix and push again', tone: TONE.bad },
  'rolled-back': { text: 'Rolled back: the new commit didn’t start', tone: TONE.warn },
  'rollback-failed': { text: 'Rollback failed too: the Pi tries again every 30 min', tone: TONE.bad },
};

// GitHub's view of a commit the Pi hasn't looked at yet (it checks every 5 minutes).
const GITHUB = {
  running: { text: 'New commit: CI running', tone: TONE.info },
  failed: { text: 'New commit failed CI', tone: TONE.bad },
  passed: { text: 'New commit: deploying within 5 min', tone: TONE.busy },
  none: { text: 'New commit has no CI run, so it won’t deploy', tone: TONE.warn },
};

/** One line saying where an app stands: the Pi's recorded state while it's
 * about GitHub's newest commit, else what GitHub says about that commit. */
function standing(a, checking) {
  if (a.queued) return { text: 'Queued: the Pi is on it', tone: TONE.busy };
  const pi = PI[a.pi?.state] && a.pi;
  // These hold whatever GitHub says: the Pi is busy, or what runs is broken.
  if (pi && (pi.state === 'deploying' || pi.state === 'rollback-failed')) return PI[pi.state];
  if (!a.container && a.kind === 'app') return { text: 'Waiting for its first deploy', tone: TONE.busy };
  const latest = a.latest?.sha;
  if (pi && (!latest || pi.sha === latest)) return PI[pi.state];
  if (!a.latest) return { text: checking ? 'Checking GitHub…' : 'GitHub not reachable', tone: TONE.quiet };
  if (a.kind === 'device') {
    if (a.unpushed) return { text: 'Has commits that aren’t on GitHub', tone: TONE.warn };
    if (latest !== a.running) return { text: 'New commit: deploy it when you like', tone: TONE.busy };
  }
  if (latest !== a.running) return GITHUB[a.latest.ci] || GITHUB.none;
  return { text: 'Up to date', tone: TONE.quiet };
}

function CommitCell({ commit, ci }) {
  if (!commit) return <span className="text-[var(--color-text-muted)]">—</span>;
  return (
    <span className="flex items-center gap-2 whitespace-nowrap">
      <span className="font-mono text-xs text-[var(--color-text-primary)]">{short(commit.sha)}</span>
      {ci && (
        <span
          className={`text-xs ${ci === 'passed' ? 'text-[var(--color-ok)]' : ci === 'failed' ? 'text-[var(--color-danger)]' : 'text-[var(--color-text-muted)]'}`}
          title={`CI ${ci}`}
        >
          {ci === 'passed' ? '✓' : ci === 'failed' ? '✕' : ci === 'running' ? '…' : '–'}
        </span>
      )}
      <span className="text-xs text-[var(--color-text-muted)]">{ago(commit.at)}</span>
    </span>
  );
}

/** What a row can do: only an app leaves, the stack itself stays. */
function Actions({ a, busy, onDeploy, onLog, onRemove }) {
  return (
    <span className="flex items-center justify-end gap-3 whitespace-nowrap">
      <button className="btn-link text-xs" onClick={() => onLog(a)}
        title={a.kind === 'device' ? 'What it has printed lately' : 'What the Pi did on its last deploys'}>Log</button>
      <button className="btn-link text-xs" disabled={busy || a.queued || a.device?.online === false} onClick={() => onDeploy(a)}
        title={a.kind === 'device' ? 'Pull the latest commit and restart it' : a.part_of ? `Start it again on ${a.part_of}'s commit` : 'Deploy the latest commit now (it still has to pass CI)'}>
        {busy && a.kind === 'device' ? 'Deploying…' : 'Deploy now'}
      </button>
      {a.kind === 'app' && (
        <button className="btn-link btn-link-danger text-xs" disabled={busy} onClick={() => onRemove(a)} title="Take it off the stack; its data stays">
          Remove
        </button>
      )}
    </span>
  );
}

/** Named as on Monitor: your apps by title, the stack's own parts a shade lighter. */
function Name({ a }) {
  return a.kind === 'stack'
    ? <span className="font-mono text-sm text-[var(--color-text-muted)]">{a.name}</span>
    : <span className="font-mono text-sm lowercase text-[var(--color-text-primary)]">{a.title}</span>;
}

/** A device's apps: a row each, or a card each where it's narrow, then a row to add one, which opens `form` in its place. */
function AppTable({ rows, onAdd, form }) {
  return (
    <div className="@container">
      <table className="hidden w-full table-fixed text-sm @4xl:table">
        {rows.length > 0 && <thead className="bg-[var(--color-bg-inset)] text-left text-[var(--color-text-muted)]">
          <tr>
            <th className="w-[22%] px-4 py-2 font-medium">App</th>
            <th className="w-[17%] px-3 py-2 font-medium">Running</th>
            <th className="w-[19%] px-3 py-2 font-medium">Latest on GitHub</th>
            <th className="w-[18%] px-3 py-2 font-medium">Status</th>
            <th className="px-4 py-2"></th>
          </tr>
        </thead>}
        <tbody className="divide-y divide-[var(--color-border)]">
          {rows.map(({ a, s, props }) => (
            <tr key={a.name} className="hover:bg-[var(--color-highlight-soft)]">
              <td className="whitespace-nowrap px-4 py-2">
                <span className="flex items-center gap-2">
                  <Name a={a} />
                  {a.part_of && <span className="text-xs text-[var(--color-text-muted)]">with {a.part_of}</span>}
                </span>
              </td>
              <td className="px-3 py-2"><CommitCell commit={a.running ? { sha: a.running, at: a.pi?.sha === a.running ? a.pi.at : null } : null} /></td>
              <td className="px-3 py-2" title={a.latest?.message}><CommitCell commit={a.latest} ci={a.latest?.ci} /></td>
              <td className={`px-3 py-2 text-xs ${s.tone}`}>{s.text}</td>
              <td className="whitespace-nowrap px-4 py-2 text-right"><Actions {...props} /></td>
            </tr>
          ))}
          {!form && <tr><td colSpan={5} className="p-0"><AddTile row label="Add an app" onClick={onAdd} /></td></tr>}
        </tbody>
      </table>
      <ul className="divide-y divide-[var(--color-border)] @4xl:hidden">
        {rows.map(({ a, s, props }) => (
          <li key={a.name} className="space-y-2 px-4 py-3">
            <div className="flex items-center gap-2">
              <Name a={a} />
              <span className={`ml-auto text-xs ${s.tone}`}>{s.text}</span>
            </div>
            <div className="flex items-center gap-3 text-xs text-[var(--color-text-muted)]">
              <span>running <span className="font-mono">{short(a.running) || '—'}</span></span>
              <span>latest <span className="font-mono">{short(a.latest?.sha) || '—'}</span></span>
              <span className="ml-auto"><Actions {...props} /></span>
            </div>
          </li>
        ))}
        {!form && <li><AddTile row label="Add an app" onClick={onAdd} /></li>}
      </ul>
      {form}
    </div>
  );
}

/** Where a table's add row was, while an app is being added: a heading, anything beside it, and Cancel. Esc cancels too. */
function Adding({ onClose, head, children }) {
  return (
    <div
      className="border-t border-[var(--color-border)] bg-[var(--color-bg-inset)]"
      onKeyDown={(e) => { if (e.key === 'Escape') onClose(); }}
    >
      <div className="flex items-center gap-3 px-4 py-2">
        <span className="shrink-0 text-sm font-medium text-[var(--color-text-primary)]">Add an app</span>
        {head}
        <button type="button" className="btn-link ml-auto shrink-0 text-sm" onClick={onClose}>Cancel</button>
      </div>
      {children}
    </div>
  );
}

/** Adding to a device: it's installed there, from a clone of its repo, not from here. */
function AddToDevice({ name, onClose }) {
  return (
    <Adding onClose={onClose}>
      <div className="px-4 pb-4 text-sm text-[var(--color-text-secondary)]">
        <p>
          Clone the repo on {name}, give it a <span className="bp-code">homestack.toml</span> with <span className="bp-code">run</span>,{' '}
          <span className="bp-code">port</span> and <span className="bp-code">health</span>, then run there:
        </p>
        <code className="bp-cmd">python3 ~/.config/home-reporter/reporter.py apply ~/folder</code>
        <p className="mt-2 text-xs text-[var(--color-text-muted)]">It starts at once and shows here on its next report.</p>
      </div>
    </Adding>
  );
}

/** What the check found: a mark for each requirement, then what to fix and what the app will be. */
function Verdict({ check, busy, onDeploy, onRecheck }) {
  if (!check) return <p className="bp-loading px-4 pb-3">Checking…</p>;
  const m = check.manifest;
  return (
    <div className="space-y-2 px-4 pb-3 text-xs">
      <p className="flex flex-wrap gap-x-4 gap-y-1">
        {check.checks.map((c) => (
          <span key={c.label} title={c.detail || undefined} className={c.ok ? 'text-[var(--color-ok)]' : 'text-[var(--color-danger)]'}>
            {c.ok ? '✓' : '✕'} <span className="text-[var(--color-text-secondary)]">{c.label}</span>
          </span>
        ))}
      </p>
      {check.checks.filter((c) => !c.ok && c.detail).map((c) => (
        <p key={c.label} className="text-[var(--color-danger)]">{c.detail}</p>
      ))}
      {m && check.ok && (
        <p className="font-mono text-[var(--color-text-muted)]">
          {m.kind === 'android'
            ? `${m.title} · phone app · ${m.package} · installed from Services`
            : `${m.title} · port ${m.port} · health ${m.health}${m.data ? ` · keeps ${m.data}` : ''}`}
        </p>
      )}
      <div className="flex items-center gap-4 pt-1">
        {check.ok && (
          <button className="btn btn-primary" disabled={busy} onClick={onDeploy}>
            {busy ? 'Adding…' : m?.kind === 'android' ? `Add ${check.name} to Phone apps` : `Deploy ${check.name}`}
          </button>
        )}
        <button className="btn-link text-sm" onClick={onRecheck}>Check again</button>
      </div>
    </div>
  );
}

/** Adding to the Pi: pick one of your repos, see what it lacks, deploy it. */
function AddApp({ onAdded, onClose }) {
  const [repos, setRepos] = useState(null);
  const [owner, setOwner] = useState('');
  const [privateHidden, setPrivateHidden] = useState(false);
  const [error, setError] = useState('');
  const [q, setQ] = useState('');
  const [picked, setPicked] = useState(null);
  const [check, setCheck] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    deployRepos()
      .then((r) => { setRepos(r.repos); setOwner(r.owner); setPrivateHidden(r.private_hidden); })
      .catch((e) => setError(e.body?.detail || 'Couldn’t list your GitHub repos.'));
  }, []);

  async function run(name) {
    setCheck(null);
    setError('');
    try {
      setCheck(await checkRepo(name));
    } catch (e) {
      setError(e.body?.detail || 'Couldn’t check that repo.');
    }
  }

  function pick(name) {
    if (picked === name) { setPicked(null); return; }
    setPicked(name);
    run(name);
  }

  async function deploy() {
    setBusy(true);
    setError('');
    try {
      await addApp(picked);
      onAdded(picked, check.manifest?.kind === 'android');
    } catch (e) {
      setError(e.body?.detail || 'Couldn’t add it.');
    } finally {
      setBusy(false);
    }
  }

  const needle = q.trim().toLowerCase();
  const shown = (repos || []).filter((r) => !needle || `${r.name} ${r.description || ''}`.toLowerCase().includes(needle));
  const filter = repos?.length > 0 && (
    <input
      autoFocus
      className="input h-7 w-full max-w-56 py-0 text-sm"
      placeholder={`Filter ${owner || 'your'} repos`}
      value={q}
      onInput={(e) => setQ(e.currentTarget.value)}
      aria-label="Filter repos"
    />
  );

  return (
    <Adding onClose={onClose} head={filter}>
      <p className="px-4 pb-2 text-xs text-[var(--color-text-muted)]">
        Needs a Dockerfile, a <span className="font-mono">homestack.toml</span> and CI. Served at /&lt;repo&gt;/ behind your sign-in; a phone app needs no Dockerfile.
      </p>
      {error && <p className="px-4 pb-2 text-sm text-[var(--color-danger)]">{error}</p>}
      {repos === null ? (
        !error && <p className="bp-loading px-4 pb-3">Loading your repos…</p>
      ) : repos.length === 0 ? (
        <p className="bp-loading px-4 pb-3">Every repo is already on the stack.</p>
      ) : shown.length === 0 ? (
        <p className="bp-loading px-4 pb-3">No repo matches.</p>
      ) : (
        <ul className="divide-y divide-[var(--color-border)] border-t border-[var(--color-border)] bg-[var(--color-bg-elevated)]">
          {shown.map((r) => (
            <li key={r.repo} className={picked === r.name ? 'bg-[var(--color-highlight-soft)]' : ''}>
              <button
                type="button"
                aria-expanded={picked === r.name}
                className="flex w-full cursor-pointer items-baseline gap-3 px-4 py-2 text-left hover:bg-[var(--color-highlight-soft)]"
                onClick={() => pick(r.name)}
              >
                <span className="shrink-0 font-mono text-sm text-[var(--color-text-primary)]">{r.name}</span>
                <span className="min-w-0 truncate text-xs text-[var(--color-text-muted)]">{r.description}</span>
                <span className="ml-auto shrink-0 text-xs text-[var(--color-text-muted)]">
                  {r.private ? 'private · ' : ''}{ago(r.pushed_at)}
                </span>
              </button>
              {picked === r.name && <Verdict check={check} busy={busy} onDeploy={deploy} onRecheck={() => run(r.name)} />}
            </li>
          ))}
        </ul>
      )}
      {privateHidden && (
        <p className="border-t border-[var(--color-border)] px-4 py-2 text-xs text-[var(--color-text-muted)]">
          Private repos show here once the dashboard has a <span className="font-mono">DEPLOY_GITHUB_TOKEN</span> (see docs/OPERATIONS.md).
        </p>
      )}
    </Adding>
  );
}

export default function DeployPage() {
  const [apps, setApps] = useKept('deploy.apps', null);
  const [githubProblem, setGithubProblem] = useKept('deploy.githubProblem', '');
  const [error, setError] = useState('');
  const [adding, setAdding] = useState(null);   // 'pi', or a device's name
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState({});
  const [logFor, setLogFor] = useState(null);

  const [latest, setLatest] = useKept('deploy.latest', {});        // name → latest commit, from GitHub
  const [checking, setChecking] = useState(false);
  const [devices, setDevices] = useKept('devices', []);
  const asking = useRef(false);
  const fresh = useFreshness(30000);
  const { done, fail } = fresh;

  // The Pi's side first (instant), then GitHub's (seconds when not cached).
  const load = useCallback(async () => {
    let r;
    try {
      r = await deployApps();
      setApps(r.apps);
      setGithubProblem(r.github_problem || '');
      setError('');
      done();
    } catch (e) {
      setError(e.body?.detail || 'Couldn’t load the deploy status.');
      fail();
      return;
    }
    if (r.apps.every((a) => a.latest) || asking.current) return;
    asking.current = true;
    setChecking(true);
    try {
      const l = await deployLatest();
      setLatest(l.latest || {});
      setGithubProblem(l.github_problem || '');
    } catch {
      setGithubProblem('GitHub isn’t answering.');
    } finally {
      asking.current = false;
      setChecking(false);
    }
  }, [setApps, setGithubProblem, setLatest, done, fail]);
  // Devices report once a minute, so their list needn't follow a deploy's 5 s.
  usePoll(() => listDevices().then(setDevices).catch(() => {}), 60000, fresh.live);

  // Faster while something is on its way out.
  const active = (apps || []).some((a) => a.queued || a.pi?.state === 'deploying' || (a.kind === 'app' && !a.container));
  usePoll(load, active ? 5000 : 30000, fresh.live);

  async function run(a, fn, message) {
    setBusy((b) => ({ ...b, [a.name]: true }));
    try {
      await fn(a.name);
      setNotice(message);
      await load();
    } catch (e) {
      setNotice(e.body?.detail || 'That didn’t work.');
    } finally {
      setBusy((b) => ({ ...b, [a.name]: false }));
    }
  }

  const fetchLog = useCallback(async () => (logFor.device
    ? (await deviceLogs(logFor.device.id, logFor.title)).text
    : (await deployLog(logFor.name, 300)).lines.join('\n')), [logFor]);

  const row = (app) => {
    const a = { ...app, latest: app.latest || latest[app.name] || null };   // GitHub's answer, when it's in
    const s = standing(a, checking);
    return { a, s, props: {
      a, busy: !!busy[a.name],
      onDeploy: (x) => (x.device
        ? run(x, () => deviceAction(x.device.id, x.title, 'deploy'), `${x.title} is on its latest commit.`)
        : run(x, deployNow, `Asked the Pi to deploy ${x.name}.`)),
      onLog: (x) => setLogFor(x),
      onRemove: (x) => window.confirm(`Remove ${x.title} from the stack? Its container stops; its repo and data stay on the Pi.`)
        && run(x, removeApp, `Removing ${x.name}.`),
    } };
  };

  return (
    <div>
      <PageBar fresh={fresh} />

      <div className="space-y-6">
      <Panel
        flush
        collapsible
        title="Raspberry Pi"
        description="Commits that pass CI deploy on their own within 5 minutes; a deploy that doesn't come up healthy is rolled back."
        aside={notice && <span className="text-xs text-[var(--color-text-secondary)]">{notice}</span>}
      >
        {error && <p className="px-4 pt-3 text-sm text-[var(--color-danger)]">{error}</p>}
        {githubProblem && <p className="px-4 pt-3 text-sm text-[var(--color-warn)]">{githubProblem}</p>}
        {apps === null ? (
          !error && <p className="bp-loading bp-loading-inset">Loading…</p>
        ) : (
          <AppTable
            rows={apps.filter((a) => !a.device).map(row)}
            onAdd={() => setAdding('pi')}
            form={adding === 'pi' && (
              <AddApp
                onClose={() => setAdding(null)}
                onAdded={(name, phone) => {
                  setAdding(null);
                  setNotice(phone ? `Added ${name} to Phone apps on Services.` : `Added ${name}. The Pi is cloning and building it.`);
                  load();
                }}
              />
            )}
          />
        )}
      </Panel>

      {devices.map((d) => (
        <Panel key={d.id} flush collapsible title={d.name} description={`${d.online ? '' : 'Offline. '}Deploys only when you ask: it pulls the latest commit and restarts the app.`}>
          <AppTable
            rows={(apps || []).filter((a) => a.device?.id === d.id).map(row)}
            onAdd={() => setAdding(d.name)}
            form={adding === d.name && <AddToDevice name={d.name} onClose={() => setAdding(null)} />}
          />
        </Panel>
      ))}
      </div>

      {logFor && (
        <LogsDrawer title={logFor.device ? `${logFor.device.name} · ${logFor.title}` : `deploy · ${logFor.name}`} fetchText={fetchLog} onClose={() => setLogFor(null)} />
      )}
    </div>
  );
}
