import { useQueryClient } from "@tanstack/react-query";
import { $api, fetchClient, type Api } from "@/api/client";
import { QueryView } from "@/shared/ui";
import { type Changes, type Man, type Mine, type MyTeam as Team, type Save, TeamEditor } from "./TeamEditor";

export const mine = (p: Api["UclSquadRow"]): Mine => ({
  id: p.playerId, name: p.name, team: p.teamName, position: p.position as Man["position"], price: p.price,
  isStarter: p.isStarter, isCaptain: p.isCaptain, benchOrder: p.benchOrder,
});

/** The squad editor with its data. `advised`: the optimizer's transfers; `after`: the squad once all are made. */
export function MyTeam({ advised, after }: { advised: Api["Transfer"][]; after?: Changes["squad"] }) {
  const qc = useQueryClient();
  const team = $api.useQuery("get", "/api/ucl/team");
  const market = $api.useQuery("get", "/api/ucl/team/market", {}, { staleTime: 60 * 60_000 });
  const players: Man[] = market.data ?? [];
  const known = new Map(players.map((p) => [p.id, p]));

  const save: Save = async (what, body) => {
    const { error, response } = await send(what, body);
    if (response.ok) {
      await qc.invalidateQueries();
      return null;
    }
    const detail = (error as { detail?: unknown } | undefined)?.detail;
    return typeof detail === "string" ? detail : "That didn't work. Try again.";
  };

  return (
    <QueryView query={team}>
      {(t) => {
        const mineNow: Team = { ...t, squad: t.squad.map(mine), playingSquad: t.playingSquad.map(mine) };
        const pairs = advised.flatMap((a) => {
          const [out, in_] = [known.get(a.out.playerId), known.get(a.in.playerId)];
          return out && in_ ? [{ out, in: in_ }] : [];
        });
        return <TeamEditor team={mineNow} advised={pairs} after={after} players={players} save={save} />;
      }}
    </QueryView>
  );
}

function send<K extends keyof Changes>(what: K, body: Changes[K]) {
  switch (what) {
    case "transfer":
      return fetchClient.POST("/api/ucl/team/transfer", { body: body as Api["UclTransfer"] });
    case "lineup":
      return fetchClient.POST("/api/ucl/team/lineup", { body: body as Api["UclLineup"] });
    case "correct":
      return fetchClient.POST("/api/ucl/team/correct", { body: body as Api["UclCorrection"] });
    case "squad":
      return fetchClient.POST("/api/ucl/team/squad", { body: body as Api["UclNewSquad"] });
    default:
      return fetchClient.POST("/api/ucl/team/undo");
  }
}
