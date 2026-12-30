"""The reason next to a Champions League start chance, and the page that lists them."""

from __future__ import annotations

from typing import Any

import pytest

from fantasy.api.schemas import ucl as S
from fantasy.leagues.ucl import views
from fantasy.leagues.ucl.start_reasons import why


def row(cls: type[S.PlayerRow] = S.PlayerRow, pid: int = 1, **kw: Any) -> Any:
    base = dict(player_id=pid, name=f"P{pid}", position="MID", team_id=1, team_name="Club", price=6.0,
                selected_pct=10.0, status_code=0, status_detail="", uefa_form=0.0, price_momentum=0.0, set_piece="")
    return cls(**{**base, **kw})


@pytest.mark.parametrize(("player", "components", "said"), [
    ({"confirmed": "start", "status_code": 1}, {}, "In the official lineup"),
    ({"confirmed": "bench"}, {}, "On the bench in the official lineup"),
    ({"confirmed": "out"}, {}, "Not in the squad for this match"),
    ({"status_code": 2, "status_detail": "suspended"}, {"club_matches": 6.0}, "Suspended"),
    ({"recent_starts": 4, "recent_matches": 5}, {"club_matches": 6.0, "minutes_share": 0.784},
     "78% of the minutes in 6 Champions League matches · started 4 of the last 5 league matches"),
    # an English club: what FPL's part says now, not the old league minutes
    ({"recent_starts": 1, "recent_matches": 5}, {"club_matches": 6.0, "minutes_share": 0.784, "league_start": 0.93},
     "78% of the minutes in 6 Champions League matches · 93% to start his club's next league match"),
    ({"status_code": 1, "status_detail": "injured"}, {"club_matches": 1.0, "minutes_share": 0.0},
     "Injured · hasn't played in the club's Champions League match"),
    ({"recent_starts": 5, "recent_matches": 5, "team_ok": False}, None, "No recent matches to go by"),  # a namesake's
    ({"status_code": 1}, None, "Doubtful · no recent matches to go by"),
])
def test_the_reason(player: dict[str, Any], components: dict[str, float] | None, said: str) -> None:
    assert why(row(**player), components) == said


def test_the_page(monkeypatch: pytest.MonkeyPatch) -> None:
    pick = dict(cls=S.UclSquadRow, is_captain=False, is_vice=False, purchase_price=5.0)
    squad = [row(pid=1, is_starter=False, bench_order=1, start_pct=0.9, **pick),
             row(pid=2, is_starter=True, bench_order=0, start_pct=0.5, **pick),
             row(pid=3, is_starter=True, bench_order=0, start_pct=0.9, **pick)]
    others = [row(pid=4, start_pct=0.4, selected_pct=30), row(pid=5, start_pct=0.95, selected_pct=40),
              row(pid=6, start_pct=0.0, selected_pct=35), row(pid=7, start_pct=0.2, team_ok=False),
              *(row(pid=100 + i, start_pct=0.1, selected_pct=0.1) for i in range(80))]
    monkeypatch.setattr(views, "current_matchday", lambda _s: 7)
    monkeypatch.setattr(views, "my_squad", lambda *_: squad)
    monkeypatch.setattr(views, "all_players", lambda *_: [*squad, *others])
    monkeypatch.setattr(views, "_playing", lambda *_: {p.team_id for p in (*squad, *others)})
    page = views.starts_page(None)  # type: ignore[arg-type]
    assert [p.player_id for p in page.squad] == [3, 2, 1]
    assert [p.player_id for p in page.doubts][:2] == [6, 4] and 7 not in [p.player_id for p in page.doubts]
    assert len(page.doubts) < views.MOST_PICKED
