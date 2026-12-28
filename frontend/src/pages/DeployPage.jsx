import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { addApp, checkRepo, deployApps, deployLatest, deployLog, deployNow, deployRepos, deviceAction, deviceLogs, listDevices, removeApp } from '../api';
import LogsDrawer from '../components/LogsDrawer.jsx';
import Panel from '../components/Panel.jsx';
import { ago } from '../lib/format';
import { useFreshness, usePoll } from '../lib/usePoll';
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

/** The commit GitHub has, when it isn't the one running: said once, not twice. */
const newer = (a) => (a.latest && a.latest.sha !== a.running ? a.latest : null);

/** The last row of a device's table, for putting another app on it. */
function AddRow({ onAdd }) {
  return (
    <button type="button" className="bp-add-row" onClick={onAdd} aria-label="Add an app" title="Add an app">
      <span aria-hidden>+</span>
    </button>
  );
}

/** A device's apps: a row each, or a card each where it's narrow, then a row to add one. */
function AppTable({ rows, onAdd }) {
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
              <td className="px-3 py-2" title={a.latest?.message}>{newer(a) ? <CommitCell commit={a.latest} ci={a.latest.ci} /> : <span className="text-[var(--color-text-muted)]">—</span>}</td>
              <td className={`px-3 py-2 text-xs ${s.tone}`}>{s.text}</td>
              <td className="whitespace-nowrap px-4 py-2 text-right"><Actions {...props} /></td>
            </tr>
          ))}
          {onAdd && <tr><td colSpan={5} className="p-0"><AddRow onAdd={onAdd} /></td></tr>}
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
              {newer(a) && <span>latest <span className="font-mono">{short(a.latest.sha)}</span></span>}
              <span className="ml-auto"><Actions {...props} /></span>
            </div>
          </li>
        ))}
        {onAdd && <li><AddRow onAdd={onAdd} /></li>}
      </ul>
    </div>
  );
}

/** Adding an app to a device: it's installed there, from a clone of its repo, not from here. */
function AddToDevice({ name, onClose }) {
  return (
    <Panel
      title={`Add an app to ${name}`}
      aside={<button className="btn btn-ghost" onClick={onClose} aria-label="Close" title="Close">×</button>}
    >
      <p className="text-sm text-[var(--color-text-secondary)]">
        Give the repo a <span className="bp-code">homestack.toml</span> with <span className="bp-code">run</span>,{' '}
        <span className="bp-code">port</span> and <span className="bp-code">health</span>, clone it on {name}, then run this there:
      </p>
      <code className="mt-1 block rounded break-all bg-[var(--color-bg-inset)] p-3 font-mono text-xs text-[var(--color-text-primary)] select-all">
        python3 ~/.config/home-reporter/reporter.py apply ~/folder
      </code>
      <p className="mt-3 text-sm text-[var(--color-text-secondary)]">It starts at once and shows here on its next report.</p>
    </Panel>
  );
}

function AddApp({ onAdded, onClose }) {
  const [repos, setRepos] = useState(null);
  const [owner, setOwner] = useState('');
  const [privateHidden, setPrivateHidden] = useState(false);
  const [error, setError] = useState('');
  const [picked, setPicked] = useState(null);
  const [check, setCheck] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    deployRepos()
      .then((r) => { setRepos(r.repos); setOwner(r.owner); setPrivateHidden(r.private_hidden); })
      .catch((e) => setError(e.body?.detail || 'Couldn’t list your GitHub repos.'));
  }, []);

  async function pick(name) {
    setPicked(name);
    setCheck(null);
    setError('');
    try {
      setCheck(await checkRepo(name));
    } catch (e) {
      setError(e.body?.detail || 'Couldn’t check that repo.');
    }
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

  return (
    <Panel
      title="Add an app"
      description={`Any repo under ${owner || 'your account'} with a Dockerfile, a homestack.toml and a CI workflow. It's served at /<repo name>/ behind your sign-in. A phone app (kind = "android") needs no Dockerfile and is installed from Services.`}
      aside={<button className="btn btn-ghost" onClick={onClose} aria-label="Close" title="Close">×</button>}
    >
      {error && <p className="mb-3 text-sm text-[var(--color-danger)]">{error}</p>}
      {repos === null ? (
        <p className="text-sm text-[var(--color-text-muted)]">{error ? '' : 'Loading your repos…'}</p>
      ) : repos.length === 0 ? (
        <p className="text-sm text-[var(--color-text-muted)]">Every repo is already on the stack.</p>
      ) : (
        <ul className="divide-y divide-[var(--color-border)] rounded border border-[var(--color-border)]">
          {repos.map((r) => (
            <li key={r.repo}>
              <button
                className={`flex w-full items-baseline gap-3 px-3 py-2 text-left hover:bg-[var(--color-highlight-soft)] ${picked === r.name ? 'bg-[var(--color-highlight-soft)]' : ''}`}
                onClick={() => pick(r.name)}
              >
                <span className="font-mono text-sm text-[var(--color-text-primary)]">{r.name}</span>
                <span className="truncate text-xs text-[var(--color-text-muted)]">{r.description}</span>
                <span className="ml-auto shrink-0 text-xs text-[var(--color-text-muted)]">
                  {r.private ? 'private · ' : ''}{ago(r.pushed_at)}
                </span>
              </button>
              {picked === r.name && (
                <div className="border-t border-[var(--color-border)] bg-[var(--color-bg-inset)] px-3 py-3">
                  {!check ? (
                    <p className="text-sm text-[var(--color-text-muted)]">Checking…</p>
                  ) : (
                    <>
                      <ul className="space-y-1 text-sm">
                        {check.checks.map((c) => (
                          <li key={c.label} className="flex gap-2">
                            <span className={c.ok ? 'text-[var(--color-ok)]' : 'text-[var(--color-danger)]'}>{c.ok ? '✓' : '✕'}</span>
                            <span className="text-[var(--color-text-primary)]">{c.label}</span>
                            {c.detail && <span className="text-[var(--color-text-muted)]">{c.detail}</span>}
                          </li>
                        ))}
                      </ul>
                      {check.manifest && (
                        <p className="mt-2 text-xs text-[var(--color-text-muted)]">
                          {check.manifest.kind === 'android'
                            ? `“${check.manifest.title}”, a phone app (${check.manifest.package}): installed from Services`
                            : <>“{check.manifest.title}” on port {check.manifest.port}, health {check.manifest.health}
                              {check.manifest.data ? `, keeps ${check.manifest.data}` : ''}</>}
                        </p>
                      )}
                      <div className="mt-3 flex items-center gap-3">
                        <button className="btn btn-primary" disabled={!check.ok || busy} onClick={deploy}>
                          {busy ? 'Adding…' : check.manifest?.kind === 'android' ? `Add ${check.name} to Phone apps` : `Deploy ${check.name}`}
                        </button>
                        <button className="btn btn-secondary" onClick={() => pick(r.name)}>Check again</button>
                      </div>
                    </>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {privateHidden && (
        <p className="mt-3 text-xs text-[var(--color-text-muted)]">
          Private repos show here once the dashboard has a <span className="font-mono">DEPLOY_GITHUB_TOKEN</span> (see docs/OPERATIONS.md).
        </p>
      )}
    </Panel>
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
      [r] = await Promise.all([deployApps(), listDevices().then(setDevices).catch(() => {})]);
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
  }, [setApps, setDevices, setGithubProblem, setLatest, done, fail]);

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

      <div className="space-y-3">
      <Panel
        flush
        title="Raspberry Pi"
        description={<span className="font-mono text-xs">deploys itself after CI · rolls back if it doesn't start</span>}
        aside={notice && <span className="text-xs text-[var(--color-text-secondary)]">{notice}</span>}
      >
        {error && <p className="px-4 pt-3 text-sm text-[var(--color-danger)]">{error}</p>}
        {githubProblem && <p className="px-4 pt-3 text-sm text-[var(--color-warn)]">{githubProblem}</p>}
        {apps === null ? (
          !error && <p className="bp-loading bp-loading-inset">Loading…</p>
        ) : (
          <AppTable rows={apps.filter((a) => !a.device).map(row)} onAdd={adding === 'pi' ? null : () => setAdding('pi')} />
        )}
      </Panel>

      {adding === 'pi' ? (
        <AddApp
          onClose={() => setAdding(null)}
          onAdded={(name, phone) => {
            setAdding(null);
            setNotice(phone ? `Added ${name} to Phone apps on Services.` : `Added ${name}. The Pi is cloning and building it.`);
            load();
          }}
        />
      ) : null}
      </div>

      {devices.map((d) => (
        <div key={d.id} className="space-y-3">
          <Panel flush title={d.name} description={<span className="font-mono text-xs">deploys when asked{d.online ? '' : ' · offline'}</span>}>
            <AppTable rows={(apps || []).filter((a) => a.device?.id === d.id).map(row)} onAdd={adding === d.name ? null : () => setAdding(d.name)} />
          </Panel>
          {adding === d.name && <AddToDevice name={d.name} onClose={() => setAdding(null)} />}
        </div>
      ))}
      </div>

      {logFor && (
        <LogsDrawer title={logFor.device ? `${logFor.device.name} · ${logFor.title}` : `deploy · ${logFor.name}`} fetchText={fetchLog} onClose={() => setLogFor(null)} />
      )}
    </div>
  );
}
