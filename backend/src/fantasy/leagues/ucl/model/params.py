"""Tunable model parameters. Overridable per deployment via the `model.params`
settings row (JSON), merged over these defaults."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass


@dataclass(slots=True)
class ModelParams:
    # Home team goals multiplier (away divides by it).
    home_adv: float = 1.12
    # Goals scored by one team in one match, before this season's results count
    # (see team_strength.goals_a_match).
    league_avg_goals: float = 1.65
    # Matchdays to look ahead in the transfer planner.
    horizon: int = 2

    @classmethod
    def load(cls, raw: str | None) -> ModelParams:
        p = cls()
        if not raw:
            return p
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return p
        for k, v in data.items():
            if hasattr(p, k) and isinstance(v, (int, float)):
                setattr(p, k, type(getattr(p, k))(v))
        return p

    def to_dict(self) -> dict:
        return asdict(self)
