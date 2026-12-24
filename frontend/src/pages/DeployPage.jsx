import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { addApp, checkRepo, deployApps, deployLatest, deployLog, deployNow, deployRepos, removeApp } from '../api';
import Icon from '../components/Icon.jsx';
import FoldRow from '../components/FoldRow.jsx';
import Loading from '../components/Loading.jsx';
import LogsDrawer from '../components/LogsDrawer.jsx';
import Notice from '../components/Notice.jsx';
import PageHeader from '../components/PageHeader.jsx';
import Panel from '../components/Panel.jsx';
import Problem from '../components/Problem.jsx';
import { ago } from '../lib/format';
import { usePoll } from '../lib/usePoll';

const short = (sha) => (sha ? sha.slice(0, 7) : '');

const TONE = {
  quiet: 'text-[var(--color-text-muted)]',
  busy: 'text-[var(--color-accent)]',
  warn: 'text-[var(--color-warn)]',
  bad: 'text-[var(--color-danger)]',
};

// The deploy script's recorded states (see record in scripts/deploy.sh), for
// the commit each one names. `word` is the short form, for a phone's rows.
const PI = {
  'waiting-for-ci': { word: 'checking…', text: 'New commit: GitHub is checking it', tone: TONE.busy },
  'no-ci': { word: 'no checks', text: 'New commit has no checks, so it won’t deploy', tone: TONE.warn },
  'ci-failed': { word: 'checks failed', text: 'New commit failed its checks', tone: TONE.bad },
  deploying: { word: 'deploying…', text: 'Deploying', tone: TONE.busy },
  failed: { word: 'didn’t start', text: 'Didn’t start: fix and push again', tone: TONE.bad },
  'rolled-back': { word: 'rolled back', text: 'Rolled back: the new commit didn’t start', tone: TONE.warn },
  'rollback-failed': { word: 'not running', text: 'Rollback failed too: the Pi tries again every 30 min', tone: TONE.bad },
};

// GitHub's view of a commit the Pi hasn't looked at yet (it checks every 5 minutes).
const GITHUB = {
  running: PI['waiting-for-ci'],
  failed: PI['ci-failed'],
  passed: { word: 'deploying soon', text: 'New commit: deploying within 5 min', tone: TONE.busy },
  none: PI['no-ci'],
};

/** Where an app stands: the Pi's recorded state while it's about GitHub's
 * newest commit, else what GitHub says about that commit. */
function standing(a, checking) {
  if (a.kind === 'phone') {
    return a.release
      ? { word: a.release.version_name, text: `Phone app: release ${a.release.version_name}`, tone: TONE.quiet }
      : { word: 'no release yet', text: 'Phone app: no release on GitHub yet', tone: TONE.warn };
  }
  if (a.queued) return { word: 'queued…', text: 'Queued: the Pi is on it', tone: TONE.busy };
  const pi = PI[a.pi?.state] && a.pi;
  // These hold whatever GitHub says: the Pi is busy, or what runs is broken.
  if (pi && (pi.state === 'deploying' || pi.state === 'rollback-failed')) return PI[pi.state];
  if (!a.container && a.kind === 'app') return { word: 'first deploy…', text: 'Waiting for its first deploy', tone: TONE.busy };
  const latest = a.latest?.sha;
  if (pi && (!latest || pi.sha === latest)) return PI[pi.state];
  if (!a.latest) {
    return checking ? { word: 'checking…', text: 'Asking GitHub…', tone: TONE.quiet } : { word: 'unknown', text: 'GitHub isn’t answering', tone: TONE.quiet };
  }
  if (latest !== a.running) return GITHUB[a.latest.ci] || GITHUB.none;
  return { word: 'up to date', text: 'Up to date', tone: TONE.quiet };
}

/** What the newest commit did, without the size its message starts with. */
const change = (a) => a.latest?.message.replace(/^(tiny|small|medium|large)\//, '');

const CHECKS = { passed: 'checks passed', failed: 'checks failed', running: 'checks running' };

/** Why an app's greyed-out actions don't apply. */
function limits(a) {
  if (a.kind === 'core') return 'Part of the stack itself, so it can’t be removed here.';
  if (a.kind === 'phone') return 'Its releases come from GitHub, and you install it from Services.';
  return null;
}

const runningCommit = (a) => (a.running ? { sha: a.running, at: a.pi?.sha === a.running ? a.pi.at : null } : null);

function CommitCell({ commit, ci }) {
  if (!commit) return <span className="text-[var(--color-text-muted)]">—</span>;
  return (
    <span className="flex items-center gap-2 whitespace-nowrap">
      <span className="font-mono text-xs text-[var(--color-text-primary)]">{short(commit.sha)}</span>
      {ci && (
        <span
          className={`text-xs ${ci === 'passed' ? 'text-[var(--color-ok)]' : ci === 'failed' ? 'text-[var(--color-danger)]' : 'text-[var(--color-text-muted)]'}`}
          aria-label={CHECKS[ci] ?? 'no checks'}
          title={CHECKS[ci] ?? 'no checks'}
        >
          {ci === 'passed' ? <Icon name="check" /> : ci === 'failed' ? <Icon name="close" /> : ci === 'running' ? '…' : '–'}
        </span>
      )}
      <span className="text-xs text-[var(--color-text-muted)]">{ago(commit.at)}</span>
    </span>
  );
}

/** The same three actions on every row, so the table reads the same throughout. */
function Actions({ a, busy, onDeploy, onLog, onRemove }) {
  const core = a.kind === 'core';
  const phone = a.kind === 'phone';
  return (
    <span className="flex items-center justify-end gap-3">
      <button className="btn-link text-xs" disabled={phone} onClick={() => onLog(a)}
        title={phone ? 'Nothing runs on the Pi: its builds are on GitHub' : 'What the Pi did on its last deploys'}>Log</button>
      <button className="btn-link text-xs" disabled={busy || a.queued || phone} onClick={() => onDeploy(a)}
        title={phone ? 'A phone app ships when GitHub publishes a release'
          : a.part_of
            ? `Start it again on ${a.part_of}'s commit`
            : 'Deploy the latest commit now, once its checks pass'}>
        Deploy now
      </button>
      <button className="btn-link btn-link-danger text-xs"
        disabled={busy || core} onClick={() => onRemove(a)}
        title={core ? 'Part of the stack itself: it can’t be removed here' : 'Stop it and take it off the stack'}>
        Remove
      </button>
    </span>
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
      onAdded(picked);
    } catch (e) {
      setError(e.body?.detail || 'Couldn’t add it.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Panel
      title="Add an app"
      description={`Pick one of ${owner || 'your'}${owner ? '’s' : ''} GitHub repos to see whether it’s ready. It opens at /<repo name>/, behind your sign-in; a phone app is installed from Services instead.`}
      aside={<button className="btn-link" onClick={onClose}>Cancel</button>}
      className="mb-6"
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
                className={`flex min-h-11 w-full cursor-pointer items-center gap-3 px-3 py-2 text-left hover:bg-[var(--color-highlight-soft)] ${picked === r.name ? 'bg-[var(--color-highlight-soft)]' : ''}`}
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
                            <span className={c.ok ? 'text-[var(--color-ok)]' : 'text-[var(--color-danger)]'}><Icon name={c.ok ? 'check' : 'close'} /></span>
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
          Private repos show here once the dashboard has a <span className="font-mono">DEPLOY_GITHUB_TOKEN</span> (see docs/APPS.md).
        </p>
      )}
    </Panel>
  );
}

export default function DeployPage() {
  const [apps, setApps] = useState(null);
  const [githubProblem, setGithubProblem] = useState('');
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [adding, setAdding] = useState(false);
  const [notice, setNotice] = useState(null);
  const dismiss = useCallback(() => setNotice(null), []);
  const [busy, setBusy] = useState({});
  const [logFor, setLogFor] = useState(null);

  const [latest, setLatest] = useState({});        // name → latest commit, from GitHub
  const [checking, setChecking] = useState(false);
  const asking = useRef(false);

  // The Pi's side first (instant), then GitHub's (seconds when not cached).
  const load = useCallback(async () => {
    let r;
    try {
      r = await deployApps();
      setApps(r.apps);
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
  }, []);

  useEffect(() => {
    load();
  }, [load]);
  // Faster while something is on its way out.
  const active = (apps || []).some((a) => a.queued || a.pi?.state === 'deploying' || (a.kind === 'app' && !a.container));
  usePoll(load, active ? 5000 : 30000);

  async function refresh() {
    setRefreshing(true);
    await load();
    setRefreshing(false);
  }

  async function run(a, fn, message) {
    setBusy((b) => ({ ...b, [a.name]: true }));
    try {
      await fn(a.name);
      setNotice({ text: message });
      await load();
    } catch (e) {
      setNotice({ text: e.body?.detail || 'That didn’t work.', bad: true });
    } finally {
      setBusy((b) => ({ ...b, [a.name]: false }));
    }
  }

  const fetchLog = useCallback(async () => (await deployLog(logFor.name, 200)).lines.join('\n'), [logFor]);

  const row = (app) => {
    const a = { ...app, latest: app.latest || latest[app.name] || null };   // GitHub's answer, when it's in
    const s = standing(a, checking);
    return { a, s, props: {
      a, busy: !!busy[a.name],
      onDeploy: (x) => run(x, deployNow, `Asked the Pi to deploy ${x.title}.`),
      onLog: (x) => setLogFor(x),
      onRemove: (x) => window.confirm(x.kind === 'phone'
        ? `Take ${x.title} off Phone apps? Copies already on phones stay installed.`
        : `Remove ${x.title} from the stack? Its container stops; its repo and data stay on the Pi.`)
        && run(x, removeApp, `Removing ${x.title}.`),
    } };
  };

  return (
    <div>
      <PageHeader
        title="Deploy"
        aside={
          <>
            <button className="btn btn-secondary" onClick={refresh} disabled={refreshing}>{refreshing ? 'Refreshing…' : 'Refresh'}</button>
            {!adding && <button className="btn btn-primary" onClick={() => setAdding(true)}>Add an app</button>}
          </>
        }
      />

      {adding && (
        <AddApp
          onClose={() => setAdding(false)}
          onAdded={(name) => { setAdding(false); setNotice({ text: `Added ${name}. The Pi is fetching and building it.` }); load(); }}
        />
      )}

      <Panel
        flush
        title="On the Pi"
        description="New commits go live on their own within 5 minutes, once their checks pass on GitHub. If one doesn’t start, the Pi goes back to the one before."
      >
        {error && <Problem onRetry={load} className="px-4 py-3">{error}</Problem>}
        {githubProblem && <p className="px-4 py-3 text-sm text-[var(--color-warn)]">{githubProblem}</p>}
        {apps === null ? (
          !error && <Loading rows={8} />
        ) : (
          <div className="@container">
            <table className="hidden min-w-full text-sm @3xl:table">
              <thead className="bg-[var(--color-bg-inset)] text-left text-[var(--color-text-muted)]">
                <tr>
                  <th className="px-4 py-2 font-medium">App</th>
                  <th className="px-3 py-2 font-medium">Running</th>
                  <th className="px-3 py-2 font-medium">Latest change on GitHub</th>
                  <th className="px-3 py-2 font-medium">Status</th>
                  <th className="px-4 py-2"></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-border)]">
                {apps.map(row).map(({ a, s, props }) => (
                  <tr key={a.name} className="hover:bg-[var(--color-highlight-soft)]">
                    <td className="whitespace-nowrap px-4 py-2">
                      <span className="flex items-center gap-2">
                        <span className="text-[var(--color-text-primary)]">{a.title}</span>
                        {a.part_of && <span className="text-xs text-[var(--color-text-muted)]">with the dashboard</span>}
                      </span>
                    </td>
                    <td className="px-3 py-2"><CommitCell commit={runningCommit(a)} /></td>
                    <td className="w-full max-w-0 px-3 py-2">
                      <span className="flex flex-col @6xl:flex-row @6xl:items-center @6xl:gap-3">
                        <CommitCell commit={a.latest} ci={a.latest?.ci} />
                        <span className="truncate text-[var(--color-text-secondary)]">{change(a)}</span>
                      </span>
                    </td>
                    <td className={`whitespace-nowrap px-3 py-2 text-xs ${s.tone}`}>{s.text}</td>
                    <td className="whitespace-nowrap px-4 py-2 text-right" title={limits(a) ?? undefined}><Actions {...props} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
            <ul className="divide-y divide-[var(--color-border)] @3xl:hidden">
              {apps.map(row).map(({ a, s, props }) => (
                <FoldRow
                  key={a.name}
                  name={a.title}
                  aside={<span className={`text-xs ${s.tone}`}>{s.word}</span>}
                  problem={s.tone === TONE.warn || s.tone === TONE.bad}
                >
                  <p className={s.tone === TONE.quiet ? 'hidden' : s.tone}>{s.text}</p>
                  {a.latest && <p>{change(a)}</p>}
                  <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
                    {a.running && (
                      <>
                        <dt className="text-[var(--color-text-muted)]">Running</dt>
                        <dd><CommitCell commit={runningCommit(a)} /></dd>
                      </>
                    )}
                    <dt className="text-[var(--color-text-muted)]">Latest</dt>
                    <dd><CommitCell commit={a.latest} ci={a.latest?.ci} /></dd>
                  </dl>
                  {limits(a) && <p className="text-[var(--color-text-muted)]">{limits(a)}</p>}
                  <Actions {...props} />
                </FoldRow>
              ))}
            </ul>
          </div>
        )}
      </Panel>

      <Notice notice={notice} onClose={dismiss} />
      {logFor && (
        <LogsDrawer title={`${logFor.title} deploys`} fetchText={fetchLog} onClose={() => setLogFor(null)} />
      )}
    </div>
  );
}
