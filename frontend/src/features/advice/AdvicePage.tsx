import { useState } from "react";
import { $api, type Api } from "@/api/client";
import { StartRecord } from "@/features/fpl/StartRecord";
import { dayLabel } from "@/features/nba/common";
import { fmt, signed } from "@/shared/format";
import { EmptyState, QueryView, Section, SubHeading } from "@/shared/ui";

type Round = Api["AdviceRound"];
type Side = Api["AdviceSide"];

const WORDS: Record<Api["AdviceLeague"]["league"], { name: string; round: string; short: string; moves: string }> = {
  UCL: { name: "Champions League", round: "matchday", short: "MD", moves: "Transfers" },
  FPL: { name: "FPL Draft", round: "gameweek", short: "GW", moves: "Waivers and pickups" },
  NFL: { name: "NFL", round: "week", short: "Week ", moves: "Pickups" },
  NBA: { name: "NBA", round: "night", short: "Day ", moves: "Pickups" },
};
const LATEST = 10;

export default function AdvicePage() {
  const q = $api.useQuery("get", "/api/advice");
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">How past advice did</h1>
        <p className="mt-1 text-sm text-[var(--muted)]">
          What the app told you before each round, next to what you did, on real points.
          {q.data?.leagues.some((l) => l.lineups.some((r) => r.rebuilt)) &&
            " Rounds with a * are from before 28 December, when the advice got several fixes. They're made again from the points the app had saved back then."}
        </p>
      </div>
      <QueryView query={q}>
        {(d) =>
          d.leagues.length === 0 ? (
            <EmptyState title="Nothing to compare yet" hint="Advice is kept with every update, and gets its points once the round is over." />
          ) : (
            d.leagues.map((l) => <League key={l.league} l={l} />)
          )
        }
      </QueryView>
      <StartRecord title="FPL start chances" />
    </div>
  );
}

const NOTE: Record<Api["AdviceLeague"]["league"], string> = {
  UCL: "Yours is the lineup the app last saw, so changes you made between the match days can be in it. The app's is from before the first match, without the changes it advises later. Automatic subs count for neither.",
  FPL: "Automatic subs count for both sides.",
  NFL: "",
  NBA: "Only nights when you started someone else than the app are listed. The app's lineup is from before the night's first game.",
};

function League({ l }: { l: Api["AdviceLeague"] }) {
  const w = WORDS[l.league];
  // most NBA nights leave nothing to choose: everyone who plays fits in
  const listed = l.league === "NBA" ? l.lineups.filter((r) => r.app.players.length || r.you?.players.length) : l.lineups;
  return (
    <Section title={w.name}>
      <Verdict rounds={l.lineups} what="lineups" word={w.round} />
      {listed.length > 0 && <Rounds rounds={listed} short={w.short} />}
      <p className="text-xs text-[var(--muted)]">{NOTE[l.league]}</p>
      {l.moves.length > 0 && (
        <>
          <SubHeading>{w.moves}</SubHeading>
          <Verdict rounds={l.moves} what="moves" word={w.round} />
          <Rounds rounds={l.moves} short={w.short} moves />
          <p className="text-xs text-[var(--muted)]">
            The app's side is what it advised before your first move. The points are what came in minus what went out, in
            that {w.round} alone.
          </p>
        </>
      )}
    </Section>
  );
}

/** "The app's lineups made 14 points more than yours in 11 gameweeks." */
function Verdict({ rounds, what, word }: { rounds: Round[]; what: string; word: string }) {
  const gains = rounds.flatMap((r) => (r.gain == null ? [] : [r.gain]));
  if (gains.length === 0) return <p className="text-sm text-[var(--muted)]">The first {word} still waits for its points.</p>;
  const total = gains.reduce((a, b) => a + b, 0);
  const better = gains.filter((g) => g > 0).length;
  const worse = gains.filter((g) => g < 0).length;
  return (
    <p className="text-sm">
      The app's {what} made{" "}
      {Math.round(total) === 0 ? (
        <b>as many points as yours</b>
      ) : (
        <>
          <b style={{ color: total > 0 ? "var(--good)" : "var(--bad)" }}>
            {fmt(Math.abs(total), 0)} points {total > 0 ? "more" : "fewer"}
          </b>{" "}
          than yours
        </>
      )}{" "}
      in {gains.length} {word}
      {gains.length > 1 && "s"}: better in {better}, worse in {worse}, level in {gains.length - better - worse}.
    </p>
  );
}

function Rounds({ rounds, short, moves = false }: { rounds: Round[]; short: string; moves?: boolean }) {
  const [all, setAll] = useState(false);
  const points = (n: number | null | undefined) => (n == null ? "–" : moves ? signed(n, 0) : fmt(n, 0));
  const more = rounds.some((r) => r.day) && rounds.length > LATEST;
  return (
    <div className="card table-wrap">
      <table className="dtable">
        <thead>
          <tr>
            <th>Round</th>
            <th className="num">App</th>
            <th className="num">You</th>
            <th className="num whitespace-nowrap">+/−</th>
          </tr>
        </thead>
        <tbody>
          {(more && !all ? rounds.slice(0, LATEST) : rounds).map((r) => (
            <tr key={r.round}>
              <td>
                <span className="font-medium">
                  {r.day ? dayLabel(r.day) : `${short}${r.round}`}
                  {r.rebuilt && " *"}
                </span>
                <Who label="App" side={r.app} moves={moves} />
                {r.you && <Who label="You" side={r.you} moves={moves} />}
              </td>
              <td className="num">
                {r.app.points == null ? (
                  <>
                    {moves ? signed(r.expected) : fmt(r.expected)}
                    <span className="block text-xs text-[var(--muted)]">expected</span>
                  </>
                ) : (
                  points(r.app.points)
                )}
              </td>
              <td className="num">{points(r.you?.points)}</td>
              <td
                className="num font-semibold"
                style={r.gain ? { color: r.gain > 0 ? "var(--good)" : "var(--bad)" } : undefined}
              >
                {r.gain == null ? "–" : r.gain === 0 ? "0" : signed(r.gain, 0)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {more && (
        <button type="button" className="btn m-2" onClick={() => setAll(!all)}>
          {all ? `Show the latest ${LATEST}` : `Show all ${rounds.length}`}
        </button>
      )}
    </div>
  );
}

const list = (ps: Side["players"]) => {
  const some = ps.slice(0, 4).map((p) => (p.points == null ? p.name : `${p.name} ${fmt(p.points, 0)}`));
  return some.join(", ") + (ps.length > 4 ? ` and ${ps.length - 4} more` : "");
};

/** Only what the two sides did differently. */
function Who({ label, side, moves }: { label: string; side: Side; moves: boolean }) {
  const captain = side.captain && `captain ${list([side.captain])}`;
  const text = moves
    ? side.players.length
      ? `${list(side.players)} for ${list(side.out)}`
      : "no change"
    : [list(side.players), captain].filter(Boolean).join(", ");
  if (!text) return null;
  return (
    <span className="block text-xs text-[var(--muted)]">
      {label}: {text}
    </span>
  );
}
