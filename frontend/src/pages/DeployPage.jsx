import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { addApp, checkRepo, deployApps, deployLatest, deployLog, deployNow, deployRepos, deviceAction, deviceLogs, removeApp } from '../api';
import LogsDrawer from '../components/LogsDrawer.jsx';
import Panel from '../components/Panel.jsx';
import { ago, secondsSince, upFor } from '../lib/format';
import { usePoll } from '../lib/usePoll';
import AddTile from '../components/AddTile.jsx';
import SidePane, { PANE_QUERY } from '../components/SidePane.jsx';
import { StateDot } from '../components/Status.jsx';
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
  if (a.failed?.length) return { text: `${a.failed.join(', ')} didn’t start: the Pi retries it`, tone: TONE.warn };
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

/** How long it has run as it is, in the accent for the first minutes after a restart. */
const FRESH_S = 600;

function Uptime({ c }) {
  const s = secondsSince(c?.since);
  const fresh = c?.state !== 'down' && s != null && s < FRESH_S;
  return <span className={fresh ? 'text-[var(--color-accent)]' : ''} title={fresh ? 'Restarted in the last 10 minutes' : undefined}>{upFor(c?.state, c?.since)}</span>;
}

/** GitHub's newest commit, when it isn't the one running. */
const newer = (a) => (a.latest?.sha && a.latest.sha !== a.running ? a.latest : null);

/** A commit: its sha, its CI mark, then `note`, or else how long ago it was made. */
function CommitCell({ commit, ci, note }) {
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
      <span className="text-xs text-[var(--color-text-muted)]">{note ?? ago(commit.at)}</span>
    </span>
  );
}

/** What a row can do. */
function Actions({ a, busy, onDeploy, onLog }) {
  return (
    <span className="flex items-center justify-end gap-3 whitespace-nowrap">
      <button className="btn-link text-xs" onClick={() => onLog(a)}
        title={a.kind === 'device' ? 'What it has printed lately' : 'What the Pi did on its last deploys'}>Log</button>
      <button className="btn-link text-xs" disabled={busy || a.queued || a.device?.online === false} onClick={() => onDeploy(a)}
        title={a.kind === 'device' ? 'Pull the latest commit and restart it' : 'Deploy the latest commit now (it still has to pass CI)'}>
        {busy && a.kind === 'device' ? 'Deploying…' : 'Deploy now'}
      </button>
    </span>
  );
}

/** Under an app's deploy log, the undo for adding it: only the apps added here leave, the stack itself stays. */
function RemoveApp({ a, onRemove }) {
  const ask = () => window.confirm(`Remove ${a.title} from the stack? Its container stops; its repo and data stay on the Pi.`) && onRemove();
  return (
    <div className="flex items-center gap-3 border-t border-[var(--color-border)] px-4 py-3">
      <span className="text-xs text-[var(--color-text-secondary)]">Stops it and takes it off the stack. Its folder and data stay on the Pi.</span>
      <button className="btn-link btn-link-danger ml-auto text-xs" onClick={ask}>Remove</button>
    </div>
  );
}

/** Named as on Monitor: your apps by title, the stack's own parts a shade lighter. */
function Name({ a }) {
  return a.kind === 'stack'
    ? <span className="font-mono text-sm text-[var(--color-text-muted)]">{a.name}</span>
    : <span className="font-mono text-sm lowercase text-[var(--color-text-primary)]">{a.title}</span>;
}

/** A device's apps: a row each, or a card each where it's narrow. */
function AppTable({ rows }) {
  if (rows.length === 0) return null;
  return (
    <div className="@container">
      <table className="hidden w-full table-fixed text-sm @4xl:table">
        <thead className="bg-[var(--color-bg-inset)] text-left text-[var(--color-text-muted)]">
          <tr>
            <th className="w-[22%] px-4 py-2 font-medium">App</th>
            <th className="w-[17%] px-3 py-2 font-medium">Running</th>
            <th className="w-[19%] px-3 py-2 font-medium">Latest on GitHub</th>
            <th className="w-[18%] px-3 py-2 font-medium">Status</th>
            <th className="px-4 py-2"></th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[var(--color-border)]">
          {rows.map(({ a, s, props }) => (
            <tr key={a.name} className="hover:bg-[var(--color-highlight-soft)]">
              <td className="whitespace-nowrap px-4 py-2">
                <Name a={a} />
              </td>
              <td className="px-3 py-2" title={newer(a) ? undefined : a.latest?.message}><CommitCell commit={a.running ? { sha: a.running } : null} note={<Uptime c={a.container} />} /></td>
              <td className="px-3 py-2" title={newer(a)?.message}><CommitCell commit={newer(a)} ci={newer(a)?.ci} /></td>
              <td className={`px-3 py-2 text-xs ${s.tone}`}>{s.text}</td>
              <td className="whitespace-nowrap px-4 py-2 text-right"><Actions {...props} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      <ul className="divide-y divide-[var(--color-border)] @4xl:hidden">
        {rows.map(({ a, s, props }) => (
          <li key={a.name} className="space-y-2 px-4 py-3">
            <div className="flex items-center gap-2">
              <Name a={a} />
              <span className={`ml-auto text-xs ${s.tone}`}>{s.text}</span>
            </div>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-[var(--color-text-muted)]">
              <span className="whitespace-nowrap font-mono" title="Running, then the newer commit on GitHub">
                {short(a.running) || '—'}
                {newer(a) && <> → {short(newer(a).sha)}</>}
              </span>
              <span className="whitespace-nowrap"><Uptime c={a.container} /></span>
              <span className="ml-auto whitespace-nowrap"><Actions {...props} /></span>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Adding an app to a device, in the side pane: what the pane says it adds to, then the steps. */
function Adding({ device, actions, onClose, children }) {
  return (
    <SidePane
      label={`Add an app to ${device}`}
      title={<h3 className="truncate text-sm font-medium text-[var(--color-text-primary)]">Add an app <span className="font-normal text-[var(--color-text-muted)]">to {device}</span></h3>}
      actions={actions}
      onClose={onClose}
    >
      <div className="@container flex-1 overflow-auto">{children}</div>
    </SidePane>
  );
}

const APPLY = 'python3 ~/.config/home-reporter/reporter.py apply ~/folder';

function AddToDevice({ name, onClose }) {
  const [copied, setCopied] = useState(false);
  const copy = () => navigator.clipboard?.writeText(APPLY).then(() => setCopied(true), () => {});
  return (
    <Adding device={name} onClose={onClose}>
      <div className="space-y-3 p-4 text-sm text-[var(--color-text-secondary)]">
        <p>
          Clone the repo on {name}, give it a <span className="bp-code">homestack.toml</span> with <span className="bp-code">run</span>,{' '}
          <span className="bp-code">port</span> and <span className="bp-code">health</span>, then run there:
        </p>
        <code className="bp-cmd">{APPLY}</code>
        <button type="button" className="btn btn-secondary" onClick={copy}>{copied ? 'Copied' : 'Copy the command'}</button>
        <p className="text-xs text-[var(--color-text-muted)]">It starts at once and shows on {name}'s table at its next report.</p>
      </div>
    </Adding>
  );
}

const PLACE = /^(Served at|Listed under)/;

/** A check's short name for a repo's row: "Dockerfile", "CI workflow", or "address" for where it would go. */
const short_label = (c) => (PLACE.test(c.label) ? 'address' : c.label.replace(/ \(.*\)$/, ''));

/** A repo in the list, on two lines: a mark for whether it can join, its name and when it was
 * pushed, then its description, or what it still needs. */
function RepoRow({ r, check, open, onPick, children }) {
  const lacking = check ? check.checks.filter((c) => !c.ok).map(short_label) : [];
  const [state, note] = check === undefined ? ['idle', 'Checking…']
    : check === false ? ['down', 'Couldn’t check']
    : check.ok ? ['up', ''] : ['down', `Needs ${lacking.join(' · ')}`];
  const warn = state === 'down' && !open;
  const line = (state === 'down' && open ? '' : note) || r.description;
  return (
    <li className={open ? 'bg-[var(--color-highlight-soft)]' : ''}>
      <button
        type="button"
        aria-expanded={open}
        className="grid w-full cursor-pointer grid-cols-[auto_1fr_auto] items-center gap-x-3 px-4 py-2 text-left hover:bg-[var(--color-highlight-soft)]"
        onClick={onPick}
      >
        <StateDot state={state} />
        <span className="truncate font-mono text-sm text-[var(--color-text-primary)]">{r.name}</span>
        <span className="whitespace-nowrap text-xs text-[var(--color-text-muted)]">{r.private ? 'private · ' : ''}{ago(r.pushed_at)}</span>
        {line && (
          <span className={`col-start-2 col-end-4 truncate text-xs ${warn ? 'text-[var(--color-danger)]' : 'text-[var(--color-text-muted)]'}`}>{line}</span>
        )}
      </button>
      {open && children}
    </li>
  );
}

/** An opened repo: each check with its mark and, when it fails, what to do; then what it will
 * be and a Deploy button, or Check again. */
function Verdict({ check, busy, onDeploy, onRecheck }) {
  if (check === undefined) return <p className="bp-loading px-4 pb-3">Checking…</p>;
  const m = check && check.manifest;
  const place = check && check.checks.find((c) => PLACE.test(c.label))?.label;
  return (
    <div className="grid grid-cols-[auto_1fr] gap-x-3 px-4 pb-4 text-xs">
      <span className="invisible" aria-hidden="true"><StateDot state="idle" /></span>
      <div className="min-w-0 space-y-3">
        {!check && <p className="text-[var(--color-danger)]">Couldn’t check that repo.</p>}
        {check && !check.ok && (
          <ul className="space-y-2">
            {check.checks.map((c) => (
              <li key={c.label} className="grid grid-cols-[auto_1fr] items-baseline gap-x-2">
                <StateDot state={c.ok ? 'up' : 'down'} />
                <span className={c.ok ? 'text-[var(--color-text-muted)]' : 'text-[var(--color-text-primary)]'}>{c.label}</span>
                {!c.ok && c.detail && <span className="col-start-2 text-[var(--color-danger)]">{c.detail}</span>}
              </li>
            ))}
          </ul>
        )}
        {check?.ok && m && (
          <p className="font-mono text-[var(--color-text-muted)]">
            {[m.title, place, m.kind === 'android' ? m.package : `port ${m.port}`, m.health && `health ${m.health}`, m.data && `keeps ${m.data}`]
              .filter(Boolean).join(' · ')}
          </p>
        )}
        <div className="flex items-center gap-4 text-sm">
          {check?.ok && (
            <button className="btn btn-primary w-full sm:w-auto" disabled={busy} onClick={onDeploy}>
              {busy ? 'Adding…' : m?.kind === 'android' ? `Add ${check.name} to Phone apps` : `Deploy ${check.name}`}
            </button>
          )}
          {!check?.ok && <button className="btn btn-secondary" onClick={onRecheck}>Check again</button>}
        </div>
      </div>
    </div>
  );
}

/** Adding to the Pi: every repo not yet on the stack, each checked as the list comes in, then one opened to deploy. */
function AddApp({ device, onAdded, onClose }) {
  const [repos, setRepos] = useState(null);
  const [owner, setOwner] = useState('');
  const [privateHidden, setPrivateHidden] = useState(false);
  const [error, setError] = useState('');
  const [q, setQ] = useState('');
  const [picked, setPicked] = useState(null);
  const [checks, setChecks] = useState({});
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    deployRepos()
      .then((r) => { setRepos(r.repos); setOwner(r.owner); setPrivateHidden(r.private_hidden); })
      .catch((e) => setError(e.body?.detail || 'Couldn’t list your GitHub repos.'));
  }, []);

  useEffect(() => {
    if (!repos) return undefined;
    let gone = false;
    const queue = repos.map((r) => r.name);
    const worker = async () => {
      while (queue.length && !gone) {
        const name = queue.shift();
        const c = await checkRepo(name).catch(() => false);
        if (!gone) setChecks((m) => ({ ...m, [name]: c }));
      }
    };
    for (let i = 0; i < 4; i += 1) worker();
    return () => { gone = true; };
  }, [repos]);

  async function recheck(name) {
    setChecks((m) => ({ ...m, [name]: undefined }));
    const c = await checkRepo(name).catch(() => false);
    setChecks((m) => ({ ...m, [name]: c }));
  }

  async function deploy() {
    setBusy(true);
    setError('');
    try {
      await addApp(picked);
      onAdded(picked, checks[picked]?.manifest?.kind === 'android');
    } catch (e) {
      setError(e.body?.detail || 'Couldn’t add it.');
    } finally {
      setBusy(false);
    }
  }

  const needle = q.trim().toLowerCase();
  const settled = repos && repos.every((r) => checks[r.name] !== undefined);
  const matching = (repos || []).filter((r) => !needle || `${r.name} ${r.description || ''}`.toLowerCase().includes(needle));
  const shown = settled ? [...matching].sort((a, b) => !!checks[b.name]?.ok - !!checks[a.name]?.ok) : matching;
  const ready = repos ? repos.filter((r) => checks[r.name]?.ok).length : 0;
  const head = repos?.length > 0 && (
    <div className="flex items-center gap-3 border-b border-[var(--color-border)] px-4 py-3">
      <input
        autoFocus={window.matchMedia(PANE_QUERY).matches}
        type="search"
        className="input min-w-0 flex-1"
        placeholder={`Filter ${owner || 'your'} repos`}
        value={q}
        onInput={(e) => setQ(e.currentTarget.value)}
        aria-label="Filter repos"
      />
      <span className="shrink-0 font-mono text-xs text-[var(--color-text-muted)]">{ready}/{repos.length} ready</span>
    </div>
  );

  return (
    <Adding device={device} onClose={onClose}>
      {head}
      {error && <p className="px-4 pt-3 text-sm text-[var(--color-danger)]">{error}</p>}
      {repos === null ? (
        !error && <p className="bp-loading p-4">Loading your repos…</p>
      ) : repos.length === 0 ? (
        <p className="bp-loading p-4">Every repo is already on the stack.</p>
      ) : shown.length === 0 ? (
        <p className="bp-loading p-4">No repo matches.</p>
      ) : (
        <ul className="divide-y divide-[var(--color-border)] border-b border-[var(--color-border)]">
          {shown.map((r) => (
            <RepoRow key={r.repo} r={r} check={checks[r.name]} open={picked === r.name} onPick={() => setPicked(picked === r.name ? null : r.name)}>
              <Verdict check={checks[r.name]} busy={busy} onDeploy={deploy} onRecheck={() => recheck(r.name)} />
            </RepoRow>
          ))}
        </ul>
      )}
      {privateHidden && (
        <p className="px-4 py-3 text-xs text-[var(--color-text-muted)]">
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
  const open = (where) => { setLogFor(null); setAdding(where); };
  const close = useCallback(() => setAdding(null), []);

  const [latest, setLatest] = useKept('deploy.latest', {});        // name → latest commit, from GitHub
  const [checking, setChecking] = useState(false);
  const [devices, setDevices] = useKept('deploy.devices', []);
  const asking = useRef(false);

  // The Pi's side first (instant), then GitHub's (seconds when not cached).
  const load = useCallback(async () => {
    let r;
    try {
      r = await deployApps();
      setApps(r.apps);
      setDevices(r.devices || []);
      setGithubProblem(r.github_problem || '');
      setError('');
    } catch (e) {
      setError(e.body?.detail || 'Couldn’t load the deploy status.');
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
  }, [setApps, setDevices, setGithubProblem, setLatest]);

  // Faster while something is on its way out.
  const active = (apps || []).some((a) => a.queued || a.pi?.state === 'deploying' || (a.kind === 'app' && !a.container));
  usePoll(load, active ? 5000 : 30000);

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
      onLog: (x) => { setAdding(null); setLogFor(x); },
    } };
  };

  return (
    <>
      <div className="space-y-6">
      <Panel
        flush
        collapsible
        footer={<AddTile row label="Add an app" onClick={() => open('pi')} />}
        title="Raspberry Pi"
        description="Commits that pass CI deploy on their own within 5 minutes; a deploy that doesn't come up healthy is rolled back."
        aside={notice && <span className="text-xs text-[var(--color-text-secondary)]">{notice}</span>}
      >
        {error && <p className="px-4 pt-3 text-sm text-[var(--color-danger)]">{error}</p>}
        {githubProblem && <p className="px-4 pt-3 text-sm text-[var(--color-warn)]">{githubProblem}</p>}
        {apps === null ? (
          !error && <p className="bp-loading bp-loading-inset">Loading…</p>
        ) : (
          <AppTable rows={apps.filter((a) => !a.device).map(row)} />
        )}
      </Panel>

      {devices.map((d) => (
        <Panel key={d.id} flush collapsible startOpen={d.online} footer={<AddTile row label="Add an app" onClick={() => open(d.name)} />} title={d.name} description={`${d.online ? '' : 'Offline. '}Deploys only when you ask: it pulls the latest commit and restarts the app.`}>
          <AppTable rows={(apps || []).filter((a) => a.device?.id === d.id).map(row)} />
        </Panel>
      ))}
      </div>

      {adding === 'pi' && (
        <AddApp
          device="Raspberry Pi"
          onClose={close}
          onAdded={(name, phone) => {
            setAdding(null);
            setNotice(phone ? `Added ${name} to Phone apps on Services.` : `Added ${name}. The Pi is cloning and building it.`);
            load();
          }}
        />
      )}
      {adding && adding !== 'pi' && <AddToDevice name={adding} onClose={close} />}
      {logFor && (
        <LogsDrawer
          title={logFor.device ? `${logFor.device.name} · ${logFor.title}` : `deploy · ${logFor.name}`}
          fetchText={fetchLog}
          onClose={() => setLogFor(null)}
          footer={logFor.kind === 'app' && <RemoveApp a={logFor} onRemove={() => { setLogFor(null); run(logFor, removeApp, `Removing ${logFor.name}.`); }} />}
        />
      )}
    </>
  );
}
