/** Adding one more to a list: a + and what it adds, as a dashed bar after the list or, with `row`, a table's last row. */
export default function AddTile({ label, onClick, row = false }) {
  return (
    <button type="button" className={row ? 'bp-add bp-add-row' : 'bp-add'} onClick={onClick}>
      <span aria-hidden>+</span>
      {label}
    </button>
  );
}
