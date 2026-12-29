import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router";

const ENTRY = /\/assets\/index-[\w-]+\.js/; // its name changes with every change to the pages
const RELOADED = "fantasy:version-reload";

/** The build the server has now; null when it can't be told. */
async function latest(): Promise<string | null> {
  try {
    const res = await fetch("/", { cache: "no-store" });
    return res.ok ? (ENTRY.exec(await res.text())?.[0] ?? null) : null;
  } catch {
    return null; // offline: the next return to the tab asks again
  }
}

function running(): string | null {
  const src = document.querySelector<HTMLScriptElement>('script[type="module"][src]')?.src ?? "";
  return ENTRY.exec(src)?.[0] ?? null;
}

/** Whether a reload may happen by itself. Not twice in a minute, so it can't loop. */
function mayReload(): boolean {
  try {
    if (Date.now() - Number(sessionStorage.getItem(RELOADED) ?? 0) < 60_000) return false;
    sessionStorage.setItem(RELOADED, String(Date.now()));
    return true;
  } catch {
    return false;
  }
}

/** A tab can stay open, or come back from the phone's memory, long after a new
 *  version went live, and then miss what's new. It looks for one when it opens and
 *  whenever you come back to it. It reloads by itself only on a page where you
 *  haven't typed, chosen or pressed anything. */
export function NewVersion({ reload = () => window.location.reload() }: { reload?: () => void }) {
  const [found, setFound] = useState(false);
  const { pathname } = useLocation();
  const touched = useRef(false);
  const go = useRef(reload);

  useEffect(() => {
    touched.current = false;
  }, [pathname]);

  useEffect(() => {
    const mine = running();
    if (!mine) return; // the dev server
    const touch = (e: Event) => {
      if (e.type !== "click" || (e.target as Element).closest?.("button, summary, label")) touched.current = true;
    };
    const look = async () => {
      if (document.visibilityState !== "visible") return;
      const now = await latest();
      if (!now || now === mine) return;
      if (!touched.current && mayReload()) go.current();
      else setFound(true);
    };
    const shown = (e: PageTransitionEvent) => {
      if (e.persisted) void look(); // back from the browser's memory
    };
    void look();
    const doc = ["input", "change", "click"];
    doc.forEach((e) => document.addEventListener(e, touch, true));
    document.addEventListener("visibilitychange", look);
    window.addEventListener("pageshow", shown);
    return () => {
      doc.forEach((e) => document.removeEventListener(e, touch, true));
      document.removeEventListener("visibilitychange", look);
      window.removeEventListener("pageshow", shown);
    };
  }, []);

  if (!found) return null;
  return (
    <div role="status" className="border-b border-[var(--border)] px-4 py-2 text-center text-sm">
      <button type="button" className="text-[var(--accent)] underline" onClick={() => go.current()}>
        New version: tap to refresh
      </button>
    </div>
  );
}
