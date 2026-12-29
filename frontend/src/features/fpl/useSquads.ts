import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { $api } from "@/api/client";

/** Asks FPL who owns whom when you open a page or come back to it, so a player
 * you've just added is in your squad without waiting for the next sync. If
 * anyone has moved, the FPL pages and Home load again. */
export function useSquads() {
  const qc = useQueryClient();
  const session = $api.useQuery("get", "/api/session", {}, { staleTime: 5 * 60_000 });
  const { data } = $api.useQuery("post", "/api/fpl/squads", {}, {
    enabled: session.data?.demo === false,
    staleTime: 60_000,
    retry: false,
  });
  const moved = data?.changed ? data.at : null;
  useEffect(() => {
    if (!moved) return;
    void qc.invalidateQueries({
      predicate: ({ queryKey: [method, path] }) =>
        method === "get" && (path === "/api/home" || String(path).startsWith("/api/fpl/")),
    });
  }, [moved, qc]);
  return data;
}
