/** A short dashed bar after a list, for adding one more to it: a + and what it adds. */
export default function AddTile({ label, onClick }) {
  return (
    <button type="button" className="bp-add" onClick={onClick}>
      <span aria-hidden>+</span>
      {label}
    </button>
  );
}
