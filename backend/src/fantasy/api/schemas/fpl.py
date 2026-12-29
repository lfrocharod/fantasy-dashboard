"""FPL Draft response models."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from fantasy.api.schemas.common import CheckItem, Schema

Horizon = Literal["short", "medium", "season"]


class GwCell(Schema):
    gw: int
    opp: str
    home: bool | None
    fdr: int
    fdr_att: int | None = None
    fdr_def: int | None = None
    xpts: float
    lo: float | None = None
    hi: float | None = None
    cs: float


class FplPlayer(Schema):
    ext_id: str
    name: str
    team: str
    pos: str
    proj: float
    horizon: float
    fit_next: float
    fit_horizon: float
    ros: float
    ros_ppg: float
    yellows: int
    yc_to_ban: int
    susp_risk: bool
    p_start: float
    provider_rank: int
    unavailable: bool
    vbd: float
    cs_prob: float
    xgi90: float
    ict90: float
    inf90: float
    cre90: float
    thr90: float
    xgc90: float
    starts: int
    status: str
    news: str
    owner: str
    owner_name: str
    available: bool
    set_piece: str
    next_opp: str
    next_fdr: int
    form: float
    minutes: float
    ppg: float
    total_points: float
    gws: list[GwCell]
    return_note: str = ""  # "back around 2 Jan", or what we assume without a date
    return_assumed: bool = False
    start_why: str = ""  # the main reason for his start chance
    start_was: float | None = None  # his chance for the gameweek before
    ml: float | None = None  # the learned model's next-GW expected points
    # derived
    opp_tag: str = ""  # "value" | "output-led" | ""


class BoardResponse(Schema):
    """Every player on the board — the players page filters/sorts this."""

    gws: list[int]
    my_ids: list[str]
    players: list[FplPlayer]


# ---- overview -----------------------------------------------------------------------


class LivePlayerRow(Schema):
    player: FplPlayer
    points: int
    minutes: int
    starter: bool
    dnp: bool
    proj: float
    role: Literal["start", "bench", "auto-in", "auto-out"]


class LiveSubstitution(Schema):
    out: str
    in_: str = Field(alias="in")


class FplLiveView(Schema):
    gw: int
    state: Literal["live", "finished"]
    secured: float
    played: int
    starters: int
    projected_finish: float
    not_played: list[str]
    auto_subs: list[LiveSubstitution]
    rows: list[LivePlayerRow]
    my_points: float | None
    opp_points: float | None
    opp_name: str | None
    # where the scored lineup came from: "event/<gw>" (that gameweek's own)
    # or an earlier one
    lineup_source: str | None
    estimated: bool


class FplSquadRow(Schema):
    player: FplPlayer
    starting: bool
    new: bool = False  # came in after the squad this one is compared with


class LineupCover(Schema):
    """Why someone who may not play starts: the man who'd come on for him."""

    starter: str
    sub: str
    starter_points: float  # if he plays
    sub_points: float


class FplLineup(Schema):
    """The lineup to set for the next gameweek."""

    gw: int
    deadline: datetime | None = None  # when it locks
    formation: str
    points: float  # projected, automatic substitutions included
    rows: list[FplSquadRow]  # the XI by position, then the bench in the order to put it in
    cover: list[LineupCover]
    since_gw: int | None = None  # compared with the squad you had in this gameweek
    gone: list[str] = []  # who has left it since


class FixtureRunRow(Schema):
    player: FplPlayer
    cells: list[GwCell]
    mean: float


class FixtureRun(Schema):
    gws: list[int]
    col_mean: list[float]
    overall: float
    rows: list[FixtureRunRow]


class ModelCheckRow(Schema):
    """How each model did on one played gameweek: mean absolute error over the
    players anyone projected for 2+ points."""

    round: int
    n: int
    shown: float | None  # the number on the pages, a mix of the next two and his season
    ml: float | None
    structural: float | None
    fpl_ep: float | None


class SquadsRead(Schema):
    at: datetime | None  # when the owners were last read from FPL
    answered: bool  # False: FPL didn't answer, what's stored stays
    changed: bool  # someone has moved: load the pages again


class FplOverview(Schema):
    teams: int
    gws: list[int]
    next_gw: int
    has_squad: bool
    lineup: FplLineup | None
    ros_per_gw: float
    my_rank: int | None
    league_size: int
    live: FplLiveView | None
    checklist: list[CheckItem]
    fixture_run: FixtureRun | None
    model_check: list[ModelCheckRow]


# ---- clubs ---------------------------------------------------------------------------


class ClubCell(Schema):
    gw: int
    opp: str
    home: bool | None
    fdr: int
    fdr_att: int
    fdr_def: int


class ClubFix(Schema):
    team: str
    cells: list[ClubCell]
    avg_fdr: float


class Shape(Schema):
    name: str  # "4-5-1", by FPL's positions
    chance: float


class PitchSpot(Schema):
    ext_id: str
    x: float  # -1 (left) to 1 (right)


class NewsLink(Schema):
    title: str
    url: str
    site: str
    at: datetime


class ClubDossier(Schema):
    team: str
    fixtures: list[ClubCell]
    avg_fdr: float
    shapes: list[Shape]  # likeliest first; the lineup is drawn in the first
    probable_xi: list[FplPlayer]
    formation: str = ""  # "4-2-3-1", by where the lineup really plays
    pitch: list[list[PitchSpot]]  # the lineup's rows, attack first
    others: list[FplPlayer]  # might start instead, or a regular who is missing
    set_pieces: dict[str, list[FplPlayer]]
    doubts: list[FplPlayer]
    key_players: list[FplPlayer]
    news: list[NewsLink]  # about the coming gameweek, newest first


class FplFixturesResponse(Schema):
    gws: list[int]
    clubs: list[ClubFix]


class FplStartsResponse(Schema):
    gw: int | None = None
    compared: bool  # last gameweek's chances were kept, so changes can be shown
    squad: list[FplPlayer]
    risers: list[FplPlayer]
    fallers: list[FplPlayer]
    free: list[FplPlayer]  # free agents likely to start, best projection first


class StartBand(Schema):
    lo: float  # chances from here up to the next band's
    players: int
    said: float  # their average chance
    started: float  # the share who started


class StartMiss(Schema):
    name: str
    club: str
    said: float
    started: bool


class StartWeek(Schema):
    gw: int
    places: int  # in all line-ups
    right: int  # starters among each club's likeliest eleven
    same: int  # of the line-up before who started again: a simple rule to beat
    misses: list[StartMiss]


class FplStartRecord(Schema):
    weeks: list[StartWeek]  # newest first
    bands: list[StartBand]  # over all weeks, likeliest first


class FplTeamsResponse(Schema):
    my_ids: list[str]
    clubs: list[ClubDossier]


# ---- optimizer -------------------------------------------------------------------------


class WaiverClaim(Schema):
    in_: FplPlayer = Field(alias="in")
    out: FplPlayer
    gain: float  # next gameweek
    gain_all: float  # over all the gameweeks shown
    backup: bool  # only counts if the first claim fails: it drops the same player


class WaiverPlan(Schema):
    gw: int | None = None
    closes_at: datetime | None = None  # claims are settled in waiver order then
    deadline: datetime | None = None  # after that, first come first served until here
    place: int | None = None  # yours in the order, 1 = first
    managers: int = 0
    claims: list[WaiverClaim]
    later: WaiverClaim | None = None  # adds little next gameweek and a lot over all of them


class FplOptimizerResponse(Schema):
    gws: list[int]
    squad: list[FplPlayer]  # by position, then 6-GW total
    best_xi_totals: list[float]  # best legal XI total per GW
    best_xi_horizon: float
    targets: dict[str, list[FplPlayer]]  # top free agents by 6-GW total: ALL / GKP / DEF / MID / FWD
    waivers: WaiverPlan
    lineup: FplLineup | None  # from the squad you have
    lineup_after: FplLineup | None  # and with the pickups in `waivers`
    stash: list[FplPlayer]


# ---- rivals ----------------------------------------------------------------------------


class Manager(Schema):
    entry_id: str
    name: str
    is_mine: bool
    players: list[FplPlayer]
    by_pos: dict[str, list[FplPlayer]]
    total_medium: float
    total_season: float


class RivalProjection(Schema):
    entry_id: str
    name: str
    proj: float
    diffs: list[FplPlayer]  # they have, you don't


class ClaimPrediction(Schema):
    rival_name: str
    weak_pos: str
    weak_starter: str
    target: FplPlayer
    gain: int


class FplRivalsResponse(Schema):
    my_proj: float
    rivals: list[RivalProjection]
    claims: list[ClaimPrediction]
    managers: list[Manager]


# ---- standings ------------------------------------------------------------------------


class FplStandingRow(Schema):
    entry_id: str
    name: str
    rank: int
    total: float
    wins: int | None
    draws: int | None
    losses: int | None
    ros: float
    final_pts: float
    proj_rank: int
    gap: float
    mine: bool
    first_pct: float | None = None
    top_half_pct: float | None = None
    mean_rank: float | None = None


class Path(Schema):
    proj_rank: int
    to_next: int
    next_name: str | None
    to_leader: int
    leader_name: str
    move_name: str | None
    move_gain: int | None


class H2hFixture(Schema):
    gw: int
    home: str
    away: str
    home_proj: float
    away_proj: float
    mine: bool
    lean: str


class FplStandingsResponse(Schema):
    is_h2h: bool
    gws_left: int
    simulated: bool
    rows: list[FplStandingRow]
    path: Path | None
    schedule: list[H2hFixture]


# ---- trades -----------------------------------------------------------------------------


class FplTradeIdea(Schema):
    rival_name: str
    give: list[FplPlayer]
    get: list[FplPlayer]
    my_gain: float
    their_gain: float


class FplTradeLab(Schema):
    horizon: Horizon
    me: Manager | None
    rivals: list[Manager]
    suggestions: list[FplTradeIdea]


class FplTradeRequest(Schema):
    give: list[str]
    get: list[str]


class FplTradeEvaluation(Schema):
    balanced: bool
    pos_give: str
    pos_get: str
    me_short: float
    me_medium: float
    me_season: float
    them_short: float
    them_medium: float
    them_season: float
    warnings: list[str]
    verdict: str
