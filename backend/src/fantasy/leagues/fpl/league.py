"""Your FPL Draft mini-league: ownership (free-agent map), standings, draft
history, and the lineups you fielded.

All public: no login. FPL shows a gameweek's lineup once its deadline passes;
the one you're still picking needs a login, so the app doesn't have it.
"""

from __future__ import annotations

from collections.abc import Mapping, Set
from typing import Any

import httpx

_BASE = "https://draft.premierleague.com/api"
_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0 Safari/537.36"


def _client(timeout: float = 30) -> httpx.Client:
    return httpx.Client(headers={"User-Agent": _UA}, timeout=timeout, follow_redirects=True)


def _get(c: httpx.Client, path: str) -> dict:
    r = c.get(f"{_BASE}/{path}")
    r.raise_for_status()
    return r.json()


def league_details(client: httpx.Client, league_id: str) -> dict:
    return _get(client, f"league/{league_id}/details")


def fetch_ownership(client: httpx.Client, league_id: str) -> tuple[dict[int, int], dict[int, str], set[int]]:
    det = league_details(client, league_id)
    return parse_ownership(det, _get(client, f"league/{league_id}/element-status").get("element_status", []))


def parse_ownership(det: dict, es: list[dict]) -> tuple[dict[int, int], dict[int, str], set[int]]:
    """-> ({element_id: owner_entry_id}, {owner_entry_id: manager/team name},
    {element_id nobody owns and nobody can add}).

    Someone who was dropped is locked until the next claims run. Before they do
    he can be claimed like anyone else; after, he has to wait a gameweek."""
    names = {
        e["entry_id"]: (e.get("entry_name")
                        or f"{e.get('player_first_name','')} {e.get('player_last_name','')}".strip())
        for e in det.get("league_entries", []) if e.get("entry_id")
    }
    owned = {row["element"]: row["owner"] for row in es if row.get("owner")}
    claims_ran = (det.get("league") or {}).get("transaction_mode") == "free-agency"
    locked = {row["element"] for row in es if claims_ran and row.get("status") == "l" and not row.get("owner")}
    return owned, names, locked


def whose(element: int, owned: Mapping[int, int], names: Mapping[int, str], locked: Set[int]) -> dict[str, Any]:
    """What a player's row says about who has him, and whether you can add him."""
    owner = owned.get(element)
    return {
        "owner": str(owner) if owner else "",
        "owner_name": names.get(owner, "") if owner else "locked" if element in locked else "",
        "available": not owner and element not in locked,
    }


def parse_standings(det: dict) -> list[dict]:
    by_le = {}
    by_le_entry = {}
    for e in det.get("league_entries", []):
        nm = (e.get("entry_name")
              or f"{e.get('player_first_name','')} {e.get('player_last_name','')}".strip())
        by_le[e["id"]] = nm
        by_le_entry[e["id"]] = e.get("entry_id")
    out = []
    for s in det.get("standings", []):
        le = s.get("league_entry")
        out.append({
            "league_entry": le,
            "entry_id": by_le_entry.get(le),
            "name": by_le.get(le, str(le)),
            "rank": s.get("rank"),
            "total": s.get("total"),
            "points_for": s.get("points_for") or s.get("event_total"),
            "points_against": s.get("points_against"),
            "w": s.get("matches_won"), "d": s.get("matches_drawn"), "l": s.get("matches_lost"),
        })
    return out


def parse_waivers(det: dict, events: dict) -> dict | None:
    """Who claims in which order, and the next gameweek's deadlines. Once the
    claims have run, FPL calls the league's mode "free-agency" until the lineup
    locks. None when the season is over, or when FPL left something out."""
    order = sorted((e["waiver_pick"], str(e["entry_id"])) for e in det.get("league_entries", [])
                   if e.get("waiver_pick") and e.get("entry_id"))
    gw = events.get("next")
    event: dict = next((e for e in events.get("data") or [] if gw and e.get("id") == gw), {})
    mode = (det.get("league") or {}).get("transaction_mode")
    if mode not in ("waivers", "free-agency") or not order or not event.get("waivers_time"):
        return None
    return {"gw": gw, "order": [entry for _, entry in order],
            "waivers_at": event["waivers_time"], "deadline": event.get("deadline_time")}


def parse_choices(client: httpx.Client, league_id: str) -> list[dict]:
    ch = _get(client, f"draft/{league_id}/choices").get("choices", [])
    return [{
        "overall": c.get("index") or c.get("pick"),
        "round": c.get("round", 0),
        "pick_in_round": c.get("pick", 0),
        "team_id": c.get("entry", 0),
        "team_name": c.get("entry_name", ""),
        "player_ext_id": c.get("element"),
        "source": "fpl",
    } for c in ch if c.get("element")]


def _picks_to_lineup(picks: list[dict], source: str) -> list[dict]:
    out = []
    for p in picks or []:
        if not p.get("element"):
            continue
        slot = int(p.get("position") or 0)
        out.append({
            "element": p["element"],
            "slot": slot,
            "starter": 1 <= slot <= 11,
            "captain": bool(p.get("is_captain")),
            "vice": bool(p.get("is_vice_captain")),
            "source": source,
        })
    out.sort(key=lambda x: x["slot"] or 99)
    return out


def fetch_gw_lineup(client: httpx.Client, entry_id: str, gw: int) -> list[dict]:
    """The lineup you fielded in gameweek `gw`, the one that scores it: [] if
    FPL won't show it (before the deadline)."""
    try:
        d = _get(client, f"entry/{entry_id}/event/{gw}")
    except (httpx.HTTPError, ValueError):
        return []
    return _picks_to_lineup(d.get("picks", []), f"event/{gw}")


def fetch_set_lineup(client: httpx.Client, entry_id: str, gw: int) -> tuple[list[str], list[str]]:
    """(starters, bench) of a gameweek that's over, as they were set: FPL puts its
    automatic substitutions into the lineup, and they're taken back here."""
    d = _get(client, f"entry/{entry_id}/event/{gw}")
    order = [str(p["element"]) for p in sorted(d.get("picks") or [], key=lambda p: p["position"])]
    for s in reversed(d.get("subs") or []):
        on, off = str(s["element_in"]), str(s["element_out"])
        if on in order[:11] and off in order[11:]:
            i, j = order.index(on), order.index(off)
            order[i], order[j] = off, on
    return order[:11], order[11:]


def fetch_my_squad(client: httpx.Client, entry_id: str, next_gw: int) -> list[dict]:
    """The latest lineup you fielded.

    Each pick: element id, `position` 1-15 (1-11 = the starting XI in the
    formation you chose, 12-15 = bench order), and captain / vice flags.
    """
    for gw in (next_gw, next_gw - 1, next_gw - 2):
        if gw < 1:
            continue
        try:
            d = _get(client, f"entry/{entry_id}/event/{gw}")
        except Exception:  # noqa: BLE001,S112
            continue
        lu = _picks_to_lineup(d.get("picks", []), f"event/{gw}")
        if lu:
            return lu
    return []
