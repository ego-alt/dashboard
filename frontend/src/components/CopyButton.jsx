import { useState } from 'preact/hooks';

const LABEL = { idle: 'Copy', copied: 'Copied', failed: 'Couldn’t copy: select it' };

export default function CopyButton({ text }) {
  const [state, setState] = useState('idle');
  const copy = () =>
    Promise.resolve()
      .then(() => navigator.clipboard.writeText(text))
      .then(() => setState('copied'), () => setState('failed'));
  return (
    <button type="button" onClick={copy} className="btn btn-secondary text-sm" aria-live="polite">
      {LABEL[state]}
    </button>
  );
}
