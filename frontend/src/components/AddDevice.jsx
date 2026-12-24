import { focus } from '../lib/focus';
import { useState } from 'preact/hooks';
import { addDevice } from '../api';
import { sentence } from '../lib/format';
import CopyButton from './CopyButton.jsx';
import Panel from './Panel.jsx';

/** Name a device, then get its key and the one command to run on it. */
export default function AddDevice({ onAdded }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');
  const [added, setAdded] = useState(null);
  const [error, setError] = useState('');
  const url = window.location.origin;
  const command = `curl -fsSk ${url}/devices/reporter.py -o home-reporter.py && python3 home-reporter.py install --url ${url}`;

  function close() {
    setOpen(false);
    setName('');
    setAdded(null);
    setError('');
  }

  async function submit(e) {
    e.preventDefault();
    try {
      setAdded(await addDevice(name));
      setError('');
      onAdded();
    } catch (err) {
      setError(sentence(err.body?.detail, 'Couldn’t add it. Names can’t have a slash.'));
    }
  }

  if (!open)
    return (
      <button onClick={() => setOpen(true)} className="btn btn-secondary text-sm">
        Add a device
      </button>
    );

  const code = 'my-2 block rounded break-all bg-[var(--color-bg-inset)] p-3 font-mono text-xs text-[var(--color-text-primary)] select-all';
  return (
    <Panel
      title={added ? `Set up ${added.name}` : 'Add a device'}
      description={added ? undefined : 'See another computer’s load and services here, beside the Pi.'}
      aside={
        <button onClick={close} className="btn-link">
          {added ? 'Done' : 'Cancel'}
        </button>
      }
    >
      {added ? (
        <ol className="list-decimal space-y-4 pl-6 text-sm text-[var(--color-text-secondary)]">
          <li>
            Run this on the device (macOS or Linux):
            <code className={code}>{command}</code>
            <CopyButton text={command} />
            <p className="mt-2">To watch a service on it, add <span className="bp-code">--service name=http://127.0.0.1:port</span>, once for each.</p>
          </li>
          <li>
            Paste its key when asked. It’s shown only this once:
            <code className={code}>{added.key}</code>
            <CopyButton text={added.key} />
          </li>
        </ol>
      ) : (
        <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
          <label className="min-w-48 flex-1 text-sm text-[var(--color-text-secondary)]">
            Name
            <input className="input mt-1" value={name} onInput={(e) => setName(e.target.value)} maxLength={60} required ref={focus} />
          </label>
          <button className="btn btn-primary text-sm">Add</button>
        </form>
      )}
      {error && <p className="mt-3 text-sm text-[var(--color-danger)]">{error}</p>}
    </Panel>
  );
}
