import { useQueryClient } from "@tanstack/react-query";
import { Link, NavLink, Navigate, Outlet, useLocation, useNavigate } from "react-router";
import { $api, fetchClient } from "@/api/client";
import { relTime } from "./format";
import { NewVersion } from "./NewVersion";
import { Loading } from "./ui";

const LINKS = [
  { to: "/", label: "Home", short: "Home", end: true },
  { to: "/ucl", label: "Champions League", short: "UCL", end: false },
  { to: "/fpl", label: "FPL Draft", short: "FPL", end: false },
  { to: "/nfl", label: "NFL", short: "NFL", end: false },
  { to: "/nba", label: "NBA", short: "NBA", end: false },
  { to: "/settings", label: "Settings", short: "Settings", end: false },
];

function TopNav({ demo }: { demo: boolean }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  async function logout() {
    await fetchClient.DELETE("/api/auth");
    qc.clear();
    navigate("/login", { replace: true });
  }
  return (
    <header className="border-b border-[var(--border)] bg-[var(--surface)]">
      <div className="mx-auto flex max-w-6xl items-center gap-2 px-3 py-1.5 sm:gap-6 sm:px-4 sm:py-2.5">
        <Link to="/" className="shrink-0 font-semibold">
          <span aria-hidden>⚽</span>
          <span className="ml-1 hidden sm:inline">Fantasy Dashboard</span>
        </Link>
        <nav className="-mx-1 flex min-w-0 flex-1 gap-3 overflow-x-auto px-1 text-sm">
          {LINKS.map((l) => (
            <NavLink
              key={l.to}
              to={l.to}
              end={l.end}
              className={({ isActive }) =>
                `shrink-0 whitespace-nowrap py-2 sm:py-0 ${isActive ? "font-medium text-[var(--accent)]" : "text-[var(--muted)]"}`
              }
            >
              <span className="sm:hidden">{l.short}</span>
              <span className="hidden sm:inline">{l.label}</span>
            </NavLink>
          ))}
        </nav>
        {!demo && (
          <button onClick={logout} className="btn shrink-0 !px-2 !py-1 text-xs sm:!px-3 sm:!py-1.5 sm:text-sm">
            Sign out
          </button>
        )}
      </div>
    </header>
  );
}

function DemoBanner() {
  return (
    <div className="border-b border-[var(--border)] bg-[color-mix(in_srgb,var(--accent)_10%,transparent)] px-4 py-2 text-center text-xs">
      <b>Live demo</b> — anonymised sample leagues, read-only. Real public player data (UEFA sample feeds,
      FPL, nflverse, ESPN); managers, team names and league results are made up.{" "}
      <a className="text-[var(--accent)] underline" href="https://github.com/lfrocharod/fantasy-dashboard">
        Source on GitHub
      </a>
    </div>
  );
}

/** App shell: requires a session (or the public demo), then renders the page. */
export function Layout() {
  const session = $api.useQuery("get", "/api/session", {}, { staleTime: 5 * 60_000 });
  const location = useLocation();
  if (session.isPending) return <Loading rows={3} />;
  if (!session.data?.authenticated) {
    const next = encodeURIComponent(location.pathname + location.search + location.hash);
    return <Navigate to={`/login?next=${next}`} replace />;
  }
  return (
    <>
      <NewVersion />
      {session.data.demo && <DemoBanner />}
      <TopNav demo={session.data.demo} />
      <main className="mx-auto max-w-6xl px-4 py-6">
        <Outlet />
      </main>
    </>
  );
}

/** When this league's data last landed. The demo's is frozen on purpose, so it says nothing there. */
function DataAge({ league, note }: { league: string; note?: string }) {
  const session = $api.useQuery("get", "/api/session", {}, { staleTime: 5 * 60_000 });
  const ages = $api.useQuery("get", "/api/freshness");
  const age = ages.data?.find((f) => f.league === league);
  if (session.data?.demo !== false || !age?.updatedAt) return null;
  return (
    <p className="mt-2 text-xs text-[var(--muted)]" style={age.stale ? { color: "var(--warn)" } : undefined}>
      Data updated {relTime(age.updatedAt)}
      {age.stale && " ⚠ The sync may be off or a login expired, so check before you act on this."}
      {note && ` · ${note}`}
      {age.note && ` · ${age.note}`}
    </p>
  );
}

/** What a finished season looks like: how it ended, and when updates come back. */
function SeasonOver({ league }: { league: string }) {
  const f = $api.useQuery("get", "/api/freshness").data?.find((x) => x.league === league);
  if (!f || f.season === "active") return null;
  return (
    <div className="card mt-3 p-3 text-sm">
      <b>{f.byHand ? "Paused in Settings." : "Season over."}</b> {!f.byHand && f.result}{" "}
      {f.byHand && f.season === "paused" ? (
        "The numbers stay as they were until you resume it there."
      ) : f.season === "wrapup" ? (
        "The numbers can still be corrected this week. After that, updates pause until the new season."
      ) : f.season === "next" ? (
        <Link to="/settings" className="text-[var(--accent)]">The new season is open: start it in Settings.</Link>
      ) : (
        "These are the final numbers. Updates start again with the new season."
      )}
    </div>
  );
}

/** Tabs inside a league (Overview, Players & FA, Team watch, …), and how old its data is. */
export function LeagueTabs({ base, tabs, note }: { base: string; tabs: [string, string][]; note?: string }) {
  const { pathname } = useLocation();
  return (
    <div>
      <nav className="flex flex-wrap border-b border-[var(--border)] sm:gap-1" aria-label="sections">
        {tabs.map(([path, label]) => (
          <NavLink
            key={path}
            to={path ? `${base}/${path}` : base}
            end={!path}
            className={({ isActive }) =>
              `-mb-px border-b-2 px-2 py-2 text-sm sm:px-3 ${
                isActive
                  ? "border-[var(--accent)] font-medium text-[var(--accent)]"
                  : "border-transparent text-[var(--muted)]"
              }`
            }
          >
            {label}
          </NavLink>
        ))}
      </nav>
      {/* as fresh as the page under it: a new page asks again */}
      <DataAge key={pathname} league={base.slice(1).toUpperCase()} note={note} />
      <SeasonOver league={base.slice(1).toUpperCase()} />
    </div>
  );
}
