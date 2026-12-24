import { useCallback, useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { addApp, checkRepo, deployApps, deployLatest, deployLog, deployNow, deployRepos, removeApp } from '../api';
import LogsDrawer from '../components/LogsDrawer.jsx';
import PageHeader from '../components/PageHeader.jsx';
import Panel from '../components/Panel.jsx';
import { ago } from '../lib/format';
import { usePoll } from '../lib/usePoll';

const short = (sha) => (sha ? sha.slice(0, 7) : '');

const TONE = {
  busy: 'text-[var(--color-accent)]',
  warn: 'text-amber-300',
  bad: 'text-[var(--color-danger)]',
};

// The deploy script's recorded states (see record in scripts/deploy.sh), for
// the commit each one names: a word for the list, a sentence for the drawer.
const PI = {
  'waiting-for-ci': { word: 'building…', text: 'Its newest commit is in CI.', tone: TONE.busy },
  'no-ci': { word: 'no CI run', text: 'Its newest commit has no CI run, so it won’t deploy.', tone: TONE.warn },
  'ci-failed': { word: 'failed CI', text: 'Its newest commit failed CI.', tone: TONE.bad },
  deploying: { word: 'deploying…', text: 'The Pi is starting it.', tone: TONE.busy },
  failed: { word: 'didn’t start', text: 'It didn’t start: fix it and push again.', tone: TONE.bad },
  'rolled-back': { word: 'rolled back', text: 'Its newest commit didn’t start, so the one before runs.', tone: TONE.warn },
  'rollback-failed': { word: 'not running', text: 'The rollback failed too: the Pi tries again every 30 min.', tone: TONE.bad },
};

// GitHub's view of a commit the Pi hasn't looked at yet (it checks every 5 minutes).
const GITHUB = {
  running: PI['waiting-for-ci'],
  failed: PI['ci-failed'],
  passed: { word: 'deploying soon…', text: 'Its newest commit passed CI and deploys within 5 min.', tone: TONE.busy },
  none: PI['no-ci'],
};

const FIRST = { word: 'first deploy…', text: 'Waiting for its first deploy.', tone: TONE.busy };
const QUEUED = { word: 'queued…', text: 'The Pi is on it.', tone: TONE.busy };
const NO_RELEASE = { word: 'no release yet', text: 'Its CI publishes the releases.', tone: TONE.warn };

/** What's happening to an app, or null when it's up to date: the Pi's recorded
 * state while it's about GitHub's newest commit, else what GitHub says of it. */
function standing(a) {
  if (a.kind === 'phone') return a.release ? null : NO_RELEASE;
  if (a.queued) return QUEUED;
  const pi = PI[a.pi?.state];
  // These hold whatever GitHub says: the Pi is busy, or what runs is broken.
  if (pi && ['deploying', 'rollback-failed'].includes(a.pi.state)) return pi;
  if (!a.container && a.kind === 'app') return FIRST;
  if (pi && (!a.latest || a.pi.sha === a.latest.sha)) return pi;
  return a.latest && a.latest.sha !== a.running ? GITHUB[a.latest.ci] || GITHUB.none : null;
}

/** What changed last: a phone app's version, or the commit's message without its size. */
function change(a) {
  return a.kind === 'phone' ? a.release?.version_name : a.latest?.message.replace(/^(tiny|small|medium|large)\//, '');
}

function shippedAt(a) {
  if (a.kind === 'phone') return a.release?.published_at;
  return a.pi?.sha === a.running ? a.pi?.at : null;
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
      description={`Any repo under ${owner || 'your account'} with a Dockerfile, a homestack.toml and a CI workflow. It's served at /<repo name>/ behind your sign-in. A phone app (kind = "android") needs no Dockerfile and is installed from Services.`}
      aside={<button className="btn btn-ghost" onClick={onClose} aria-label="Close" title="Close">×</button>}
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
                            <span className={c.ok ? 'text-green-400' : 'text-[var(--color-danger)]'}>{c.ok ? '✓' : '✕'}</span>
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
  const [adding, setAdding] = useState(false);
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(null);         // the app whose drawer is open
  const [latest, setLatest] = useState({});        // name → latest commit, from GitHub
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
    try {
      const l = await deployLatest();
      setLatest(l.latest || {});
      setGithubProblem(l.github_problem || '');
    } catch {
      setGithubProblem('GitHub isn’t answering.');
    } finally {
      asking.current = false;
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);
  // Faster while something is on its way out.
  const active = (apps || []).some((a) => a.queued || a.pi?.state === 'deploying' || (a.kind === 'app' && !a.container));
  usePoll(load, active ? 5000 : 30000);

  async function run(fn, message) {
    setBusy(true);
    try {
      await fn(current.name);
      setNotice(message);
      await load();
    } catch (e) {
      setNotice(e.body?.detail || 'That didn’t work.');
    } finally {
      setBusy(false);
    }
  }

  function remove() {
    const warning = current.kind === 'phone'
      ? `Take ${current.title} off Phone apps? Copies already on phones stay installed.`
      : `Remove ${current.title} from the stack? Its container stops; its repo and data stay on the Pi.`;
    if (!window.confirm(warning)) return;
    run(removeApp, `Removing ${current.title}.`);
    setOpen(null);
  }

  // The MCP server ships with the dashboard: it shows there, and only when it's in trouble.
  const all = (apps || []).map((a) => ({ ...a, latest: a.latest || latest[a.name] || null }));
  const rows = all.filter((a) => !a.part_of).map((a) => {
    const states = [a, ...all.filter((p) => p.part_of === a.name)].map(standing);
    return { ...a, state: states.find(Boolean) };
  });
  const current = rows.find((a) => a.name === open);
  const notes = current?.release?.notes;
  const phone = current?.kind === 'phone';
  const fetchText = useMemo(
    () => (phone ? async () => notes || '' : async () => (await deployLog(open, 200)).lines.join('\n')),
    [open, phone, notes],
  );
  const close = useCallback(() => setOpen(null), []);

  return (
    <div>
      <PageHeader
        title="Deploy"
        aside={!adding && <button className="btn btn-primary" onClick={() => setAdding(true)}>Add an app</button>}
      />

      {adding && (
        <AddApp
          onClose={() => setAdding(false)}
          onAdded={(name) => { setAdding(false); setNotice(`Added ${name}. The Pi is cloning and building it.`); load(); }}
        />
      )}

      {notice && <p className="mb-3 text-sm text-[var(--color-text-secondary)]" aria-live="polite">{notice}</p>}
      {error && <p className="mb-3 text-sm text-[var(--color-danger)]">{error}</p>}
      {githubProblem && <p className="mb-3 text-sm text-amber-300">{githubProblem}</p>}
      {apps === null ? (
        !error && <p className="text-sm text-[var(--color-text-muted)]">Loading…</p>
      ) : (
        <ul className="bp-card divide-y divide-[var(--color-border)] overflow-hidden">
          {rows.map((a) => (
            <li key={a.name}>
              <button
                onClick={() => setOpen(a.name)}
                className="flex w-full cursor-pointer flex-wrap items-baseline gap-x-4 gap-y-0.5 px-4 py-2.5 text-left text-sm hover:bg-[var(--color-highlight-soft)] sm:flex-nowrap"
              >
                <span className="flex-1 text-[var(--color-text-primary)] sm:w-28 sm:flex-none">{a.title}</span>
                <span className={`shrink-0 text-xs sm:order-last ${a.state ? a.state.tone : 'text-[var(--color-text-muted)]'}`}>
                  {a.state ? a.state.word : ago(shippedAt(a))}
                </span>
                <span className="w-full truncate text-[var(--color-text-secondary)] sm:w-auto sm:min-w-0 sm:flex-1">{change(a)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {current && (
        <LogsDrawer key={open} title={current.title} still={phone} fetchText={fetchText} onClose={close}>
          <p className={`text-sm ${current.state ? current.state.tone : 'text-[var(--color-text-secondary)]'}`}>
            {current.state ? current.state.text : phone ? `Version ${change(current)}, installed from Services.` : `Up to date, on ${short(current.running) || 'an unknown commit'}.`}
          </p>
          <div className="mt-2 flex gap-4 text-xs empty:hidden">
            {!phone && (
              <button className="btn-link" disabled={busy || current.queued} onClick={() => run(deployNow, `Asked the Pi to deploy ${current.title}.`)}>
                Deploy now
              </button>
            )}
            {current.kind !== 'core' && (
              <button className="btn-link btn-link-danger" disabled={busy} onClick={remove}>
                Remove
              </button>
            )}
          </div>
        </LogsDrawer>
      )}
    </div>
  );
}
