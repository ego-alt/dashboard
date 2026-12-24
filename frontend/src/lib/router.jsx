import { useEffect, useState } from 'preact/hooks';

/** The pages' addresses: links that change the page without loading it again. */

const MOVED = 'moved';

export function navigate(to, { replace = false } = {}) {
  history[replace ? 'replaceState' : 'pushState'](null, '', to);
  if (!replace) scrollTo(0, 0);
  dispatchEvent(new Event(MOVED));
}

/** The address now, as a URL. */
export function useAddress() {
  const [href, setHref] = useState(location.href);
  useEffect(() => {
    const follow = () => setHref(location.href);
    follow();
    addEventListener(MOVED, follow);
    addEventListener('popstate', follow);
    return () => {
      removeEventListener(MOVED, follow);
      removeEventListener('popstate', follow);
    };
  }, []);
  return new URL(href);
}

export function Link({ to, ...rest }) {
  const go = (e) => {
    if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    navigate(to);
  };
  return <a href={to} onClick={go} {...rest} />;
}

/** A link that knows whether you're there: on its page, or with `within`, on one under it. */
export function NavLink({ to, within, className, ...rest }) {
  const { pathname } = useAddress();
  const here = pathname === to || (within && pathname.startsWith(`${to}/`));
  return <Link to={to} className={className(here)} aria-current={here ? 'page' : undefined} {...rest} />;
}

export function Redirect({ to }) {
  useEffect(() => navigate(to, { replace: true }), [to]);
  return null;
}
