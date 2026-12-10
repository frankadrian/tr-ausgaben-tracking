/** Navigation innerhalb der App ohne Neuladen (App.tsx hört auf popstate). */
export function go(url: string) {
  window.history.pushState(null, "", url);
  window.dispatchEvent(new PopStateEvent("popstate"));
  window.scrollTo(0, 0);
}

/** Props für einen internen Link: normaler href (Mittelklick/neuer Tab geht), Klick ohne Neuladen. */
export function linkProps(url: string) {
  return {
    href: url,
    onClick: (e: { preventDefault: () => void; metaKey?: boolean; ctrlKey?: boolean; button?: number }) => {
      if (e.metaKey || e.ctrlKey || (e.button ?? 0) !== 0) return;
      e.preventDefault();
      go(url);
    },
  };
}
