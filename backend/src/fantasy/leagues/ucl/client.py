"""UEFA's public addresses for the Champions League fantasy game.

`services/feeds/...` is plain JSON that its site reads before anyone signs in:
players, fixtures, clubs, the settings and the live points. No login, no cookie,
and the app says who it is. What needs a login (your squad, private leagues)
isn't asked for: the app keeps your squad itself (team.py).

Everything is keyed off a competition id (currently **90**) and the matchday.
Overridable via env: UEFA_COMP_ID, UEFA_FEEDS_BASE.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Self

import httpx


def _env(name: str, default: str) -> str:
    v = os.environ.get(name)
    return v if v else default


COMP_ID = _env("UEFA_COMP_ID", "90")
FEEDS_BASE = _env("UEFA_FEEDS_BASE", "https://gaming.uefa.com/en/uclfantasy/services/feeds")
HEADERS = {"User-Agent": "fantasy-dashboard/1.0", "Accept": "application/json"}


class UefaError(RuntimeError):
    pass


class UefaRefused(UefaError):
    """UEFA doesn't want to be asked. Nothing more is, until the next update."""


@dataclass
class UefaClient:
    comp_id: str = COMP_ID
    timeout: float = 30.0
    # matchday-live mode: cache-bust the static feeds (Akamai serves the
    # players / fixtures JSON stale for minutes otherwise, so live points and
    # scores wouldn't move between `--live` runs).
    bust_cache: bool = False
    # Tests pass an httpx.MockTransport. An explicit transport also stops httpx
    # from routing through proxies in the environment, so a fake stays offline.
    transport: httpx.BaseTransport | None = None

    refused: bool = False
    _client: httpx.Client | None = None

    def __enter__(self) -> Self:
        self._client = httpx.Client(
            headers=HEADERS, timeout=self.timeout, follow_redirects=True,
            transport=self.transport,
        )
        return self

    def __exit__(self, *exc: object) -> None:
        if self._client:
            self._client.close()

    # -- low level ---------------------------------------------------------

    def _feed(self, path: str, *, bust: bool = False) -> Any:
        assert self._client is not None
        if self.refused:
            raise UefaRefused("not asked again")
        url, headers = f"{FEEDS_BASE}/{path}", {}
        if bust:
            url += f"?_={int(time.time() * 1000)}"
            headers = {"Cache-Control": "no-cache", "Pragma": "no-cache"}
        r = self._client.get(url, headers=headers)
        if r.status_code in (401, 403, 429):
            self.refused = True
            raise UefaRefused(f"UEFA answered {r.status_code}")
        r.raise_for_status()
        try:
            return r.json()
        except ValueError:  # a page put in the way
            self.refused = True
            raise UefaRefused("UEFA sent a page instead of data") from None

    # -- public feeds (no auth) -----------------------------------------

    def get_config(self) -> dict:
        return self._feed("config/web.json")

    def get_teams(self, lang: str = "en") -> Any:
        return self._feed(f"teams/teams_{self.comp_id}_{lang}.json")

    def get_fixtures(self, lang: str = "en") -> Any:
        # Static, Akamai-cached — bust it in --live so scores/statuses move.
        return self._feed(f"fixtures/fixtures_{self.comp_id}_{lang}.json", bust=self.bust_cache)

    def get_players(self, matchday: int, lang: str = "en") -> Any:
        return self._feed(
            f"players/players_{self.comp_id}_{lang}_{matchday}.json", bust=self.bust_cache
        )

    # -- live scoring feeds (matchday only; the static feeds above lag) --
    # These are already real-time — no cache-buster (a stray query param can
    # trip UEFA's WAF with a 403).

    def get_live_player_points(self) -> Any:
        """{data.value.totalPoints: {playerId: pts}, data.value.scores:
        {matchId: {phase, scoreLine, …}}} — the authoritative live fantasy
        points. The `players_*` feed's `curGDPts` stays 0 during play."""
        return self._feed(f"scoring/live-players-points_{self.comp_id}.json")

    def get_live_match(self, match_id: int) -> Any:
        """Per-match live detail: `data.value.pStats[]` (each has `oF` minutes),
        `scoreLine`, `phase`."""
        return self._feed(f"scoring/live-scores_{self.comp_id}_{match_id}.json")


__all__ = ["COMP_ID", "UefaClient", "UefaError", "UefaRefused"]
