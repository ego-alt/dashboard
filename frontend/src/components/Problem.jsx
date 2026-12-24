/** Something that couldn't be loaded, and the way to try again. */
export default function Problem({ children, onRetry, className = '' }) {
  return (
    <p role="alert" className={`flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-[var(--color-danger)] ${className}`}>
      {children}
      <button onClick={onRetry} className="btn btn-secondary text-sm">
        Try again
      </button>
    </p>
  );
}
