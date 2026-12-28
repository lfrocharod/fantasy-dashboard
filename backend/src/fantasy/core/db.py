"""Thin Postgres layer over psycopg3. Upserts keyed on UEFA ids so every run is
idempotent."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import psycopg

from fantasy.leagues.ucl.types import (
    Fixture,
    LeagueEntry,
    Player,
    PlayerForm,
    PlayerStat,
    Projection,
    SquadPick,
    Team,
)

LOCK_LASTS = "6min"  # of a sync that was cut off

class DB:
    def __init__(self, url: str):
        # psycopg wants "postgresql://"; accept the "postgres://" many tools emit.
        self.url = url.replace("postgres://", "postgresql://", 1)
        self._conn: psycopg.Connection | None = None

    def _fresh(self) -> psycopg.Connection:
        return psycopg.connect(
            self.url, autocommit=True, connect_timeout=15,
            keepalives=1, keepalives_idle=30,
            # Neon's pooled address (the website's): see core/database.py
            prepare_threshold=None if "-pooler." in self.url else 5,
        )

    def _connect(self) -> psycopg.Connection:
        # A long scrape between DB calls can silently drop the Neon socket, and
        # psycopg doesn't always mark it .closed — probe cheaply and reconnect.
        if self._conn is not None and not self._conn.closed:
            try:
                self._conn.execute("select 1")
                return self._conn
            except psycopg.Error:
                try:
                    self._conn.close()
                except psycopg.Error:
                    pass
                self._conn = None
        if self._conn is None:
            self._conn = self._fresh()
        return self._conn

    @contextmanager
    def conn(self) -> Iterator[psycopg.Connection]:
        yield self._connect()

    @contextmanager
    def sync_lock(self, sport: str, wait: int = 120) -> Iterator[bool]:
        """One sync of a league at a time, wherever it runs. The lock lives in an
        open transaction on a connection of its own, so it also works through
        Neon's pooler and goes away with the process. Yields False when another
        sync still holds it after `wait` seconds."""
        with psycopg.connect(self.url, connect_timeout=15) as c:
            held = True
            try:
                c.execute("select set_config('lock_timeout', %s, true)", (f"{wait}s",))
                # A host that freezes the process keeps the connection open. The database
                # then ends it itself, a little after the longest run Vercel allows.
                c.execute("select set_config('idle_in_transaction_session_timeout', %s, true)", (LOCK_LASTS,))
                c.execute("select pg_advisory_xact_lock(hashtext('fantasy-sync'), hashtext(%s))", (sport,))
            except psycopg.errors.LockNotAvailable:
                held = False
            try:
                yield held
            finally:
                try:
                    c.rollback()
                except psycopg.Error:
                    pass  # the connection dropped, and the lock with it

    def board_ages(self) -> dict[str, float]:
        """Hours since each draft league's board was last rebuilt."""
        with self.conn() as c:
            return {s: float(h) for s, h in c.execute(
                "select sport, extract(epoch from now() - max(updated_at)) / 3600 from draft_players group by 1")}

    def _many(self, sql: str, rows: list[tuple], *, atomic_delete: str | None = None,
              delete_args: tuple = ()) -> None:
        """Batched write. psycopg3 pipelines executemany, so this is ~1 round-trip
        instead of N. `atomic_delete` runs a DELETE + the inserts in one txn."""
        if not rows and atomic_delete is None:
            return

        def _do(conn: psycopg.Connection) -> None:
            if atomic_delete is not None:
                with conn.transaction(), conn.cursor() as cur:
                    cur.execute(atomic_delete, delete_args)
                    if rows:
                        cur.executemany(sql, rows)
            else:
                with conn.cursor() as cur:
                    cur.executemany(sql, rows)

        try:
            _do(self._connect())
        except psycopg.OperationalError:
            self._conn = None
            _do(self._connect())

    def close(self) -> None:
        if self._conn is not None and not self._conn.closed:
            self._conn.close()

    # ---- settings ----------------------------------------------------------

    def get_settings(self, keys: list[str]) -> dict[str, str]:
        with self.conn() as c:
            rows = c.execute(
                "select key, value from settings where key = any(%s)", (keys,)
            ).fetchall()
        return {k: v for k, v in rows}

    def set_setting(self, key: str, value: str) -> None:
        with self.conn() as c:
            c.execute(
                """insert into settings (key, value, updated_at)
                   values (%s, %s, now())
                   on conflict (key) do update set value = excluded.value, updated_at = now()""",
                (key, value),
            )
            c.commit()

    # ---- reference data --------------------------------------------------

    def upsert_teams(self, teams: list[Team]) -> None:
        self._many(
            """insert into teams (uefa_team_id, name, code, attack_rating, defence_rating, updated_at)
               values (%s,%s,%s,%s,%s, now())
               on conflict (uefa_team_id) do update set
                 name=excluded.name, code=excluded.code,
                 attack_rating=excluded.attack_rating,
                 defence_rating=excluded.defence_rating, updated_at=now()""",
            [(t.uefa_team_id, t.name, t.code, t.attack_rating, t.defence_rating) for t in teams],
        )

    def upsert_players(self, players: list[Player]) -> None:
        self._many(
            """insert into players
               (uefa_player_id, name, display_name, team_id, position, price,
                uefa_total_points, uefa_form, selected_pct, price_momentum, status_code,
                status_detail, set_piece, fbref_id, understat_id, updated_at)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())
               on conflict (uefa_player_id) do update set
                 name=excluded.name, display_name=excluded.display_name,
                 team_id=excluded.team_id, position=excluded.position,
                 price=excluded.price, uefa_total_points=excluded.uefa_total_points,
                 uefa_form=excluded.uefa_form, selected_pct=excluded.selected_pct,
                 price_momentum=excluded.price_momentum,
                 status_code=excluded.status_code, status_detail=excluded.status_detail,
                 set_piece=excluded.set_piece,
                 fbref_id=coalesce(excluded.fbref_id, players.fbref_id),
                 understat_id=coalesce(excluded.understat_id, players.understat_id),
                 updated_at=now()""",
            [
                (p.uefa_player_id, p.name, p.name, p.team_id, p.position, p.price,
                 p.uefa_total_points, p.uefa_form, p.selected_pct, p.price_momentum,
                 p.status_code, p.status_detail, p.set_piece, p.fbref_id, p.understat_id)
                for p in players
            ],
        )

    def load_set_piece_overrides(self) -> dict[int, dict]:
        """player_id -> {pen_rank, fk_rank, ck_rank, note} from the hand-edited
        override table (wins over the computed guess)."""
        try:
            with self._connect().cursor() as cur:
                cur.execute(
                    "select player_id, pen_rank, fk_rank, ck_rank, note from set_piece_roles"
                )
                return {
                    r[0]: {"pen_rank": r[1], "fk_rank": r[2], "ck_rank": r[3], "note": r[4]}
                    for r in cur.fetchall()
                }
        except psycopg.Error:
            return {}

    def set_player_external_ids(self, mapping: dict[int, tuple[str | None, str | None]]) -> None:
        self._many(
            "update players set fbref_id=%s, understat_id=%s, updated_at=now() where uefa_player_id=%s",
            [(fb, us, pid) for pid, (fb, us) in mapping.items()],
        )

    def upsert_player_stats(self, stats: list[PlayerStat]) -> None:
        self._many(
            """insert into player_stats
               (player_id, scope, minutes, matches, npxg90, xag90, shots90, sca90, save_pct, source, updated_at)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())
               on conflict (player_id, scope) do update set
                 minutes=excluded.minutes, matches=excluded.matches,
                 npxg90=excluded.npxg90, xag90=excluded.xag90,
                 shots90=excluded.shots90, sca90=excluded.sca90,
                 save_pct=excluded.save_pct, source=excluded.source, updated_at=now()""",
            [
                (s.player_id, s.scope, s.minutes, s.matches, s.npxg90, s.xag90,
                 s.shots90, s.sca90, s.save_pct, s.source)
                for s in stats
            ],
        )

    def replace_player_form(self, rows: list[PlayerForm]) -> None:
        cols = (
            "player_id, source, source_team, team_ok, role, role_note, recent_matches, "
            "recent_starts, recent_minutes, recent_goals, recent_assists, recent_npxg, "
            "recent_xa, recent_shots, season_minutes, season_npxg90, season_xa90, "
            "start_prob, hot_score, avg_rating, matches_14d, comps"
        )
        upd = ", ".join(f"{c}=excluded.{c}" for c in cols.split(", ") if c != "player_id")
        self._many(
            f"""insert into player_form ({cols}, updated_at)
                values ({",".join(["%s"] * 22)}, now())
                on conflict (player_id) do update set {upd}, updated_at=now()""",
            [
                (f.player_id, f.source, f.source_team, f.team_ok, f.role, f.role_note,
                 f.recent_matches, f.recent_starts, f.recent_minutes, f.recent_goals,
                 f.recent_assists, f.recent_npxg, f.recent_xa, f.recent_shots,
                 f.season_minutes, f.season_npxg90, f.season_xa90, f.start_prob, f.hot_score,
                 f.avg_rating, f.matches_14d, f.comps)
                for f in rows
            ],
        )

    def delete_player_form(self, player_ids: list[int]) -> None:
        """Drop stored form for these players (used to evict stale youth/reserve
        rows once a fresher, more complete scrape supersedes their club)."""
        self._many(
            "delete from player_form where player_id = %s",
            [(pid,) for pid in player_ids],
        )

    def load_player_form(self) -> dict[int, PlayerForm]:
        with self.conn() as c:
            rows = c.execute(
                """select player_id, source, source_team, team_ok, role, role_note,
                          recent_matches, recent_starts, recent_minutes, recent_goals,
                          recent_assists, recent_npxg, recent_xa, recent_shots,
                          season_minutes, season_npxg90, season_xa90, start_prob, hot_score,
                          avg_rating, matches_14d, comps
                   from player_form"""
            ).fetchall()
        return {
            r[0]: PlayerForm(
                player_id=r[0], source=r[1], source_team=r[2], team_ok=r[3], role=r[4],
                role_note=r[5], recent_matches=r[6], recent_starts=r[7], recent_minutes=r[8],
                recent_goals=r[9], recent_assists=r[10], recent_npxg=r[11], recent_xa=r[12],
                recent_shots=r[13], season_minutes=r[14], season_npxg90=r[15],
                season_xa90=r[16], start_prob=r[17], hot_score=r[18], avg_rating=r[19],
                matches_14d=r[20], comps=r[21],
            )
            for r in rows
        }

    def upsert_fixtures(self, fixtures: list[Fixture]) -> None:
        self._many(
            """insert into fixtures
               (uefa_match_id, matchday, home_team_id, away_team_id, kickoff, status,
                home_goals, away_goals, home_xg_est, away_xg_est, updated_at)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())
               on conflict (uefa_match_id) do update set
                 matchday=excluded.matchday, home_team_id=excluded.home_team_id,
                 away_team_id=excluded.away_team_id, kickoff=excluded.kickoff,
                 status=excluded.status, home_goals=excluded.home_goals,
                 away_goals=excluded.away_goals, home_xg_est=excluded.home_xg_est,
                 away_xg_est=excluded.away_xg_est, updated_at=now()""",
            [
                (f.uefa_match_id, f.matchday, f.home_team_id, f.away_team_id, f.kickoff,
                 f.status, f.home_goals, f.away_goals, f.home_xg_est, f.away_xg_est)
                for f in fixtures
            ],
        )

    def replace_projections(self, matchday: int, projections: list[Projection], model_version: str) -> None:
        self._many(
            """insert into projections
               (player_id, matchday, p_start, exp_minutes, xpts, xpts_captain, value,
                xpts_high, xpts_low, components, model_version, generated_at)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())""",
            [
                (p.player_id, p.matchday, p.p_start, p.exp_minutes, p.xpts,
                 p.xpts_captain, p.value, p.xpts_high, p.xpts_low,
                 json.dumps(p.components), model_version)
                for p in projections
            ],
            atomic_delete="delete from projections where matchday=%s",
            delete_args=(matchday,),
        )

    def upsert_player_scores(self, rows: list[tuple[int, int, int, bool, bool]]) -> None:
        """rows: (player_id, matchday, points, played, final). Idempotent on
        (player_id, matchday)."""
        self._many(
            """insert into player_scores (player_id, matchday, points, played, final, updated_at)
               values (%s,%s,%s,%s,%s, now())
               on conflict (player_id, matchday) do update set
                 points=excluded.points,
                 played=(player_scores.played or excluded.played),
                 final=(player_scores.final or excluded.final), updated_at=now()""",
            rows,
        )

    def load_player_scores(self, matchday: int) -> dict[int, tuple[int, bool, bool]]:
        """player_id -> (points, played, final) for one matchday."""
        with self.conn() as c:
            rows = c.execute(
                "select player_id, points, played, final from player_scores where matchday=%s",
                (matchday,),
            ).fetchall()
        return {r[0]: (r[1], r[2], r[3]) for r in rows}

    def insert_live_snapshot(
        self, matchday: int, secured: float, projected: float, pre_match: float,
        state: str, blob: dict,
    ) -> None:
        with self.conn() as c:
            c.execute(
                """insert into live_snapshots
                   (matchday, captured_at, secured, projected, pre_match, state, blob)
                   values (%s, now(), %s, %s, %s, %s, %s)""",
                (matchday, secured, projected, pre_match, state, json.dumps(blob)),
            )
            c.commit()

    def load_league_standings(self, league_id: str, matchday: int) -> list[LeagueEntry]:
        with self.conn() as c:
            rows = c.execute(
                """select entry_id, manager_name, team_name, points, total_points,
                          rank, prev_rank, squad
                   from league_standings where league_id=%s and matchday=%s
                   order by rank""",
                (league_id, matchday),
            ).fetchall()
        out: list[LeagueEntry] = []
        for r in rows:
            e = LeagueEntry(
                entry_id=r[0], manager_name=r[1], team_name=r[2], matchday=matchday,
                points=r[3], total_points=r[4], rank=r[5], prev_rank=r[6],
            )
            e.squad = r[7] if isinstance(r[7], list) else (json.loads(r[7]) if r[7] else [])
            out.append(e)
        return out

    def has_projections(self, matchday: int) -> bool:
        with self.conn() as c:
            row = c.execute(
                "select count(*) from projections where matchday=%s", (matchday,)
            ).fetchone()
            n = row[0] if row else 0
        return bool(n)

    def load_projections(self, matchday: int) -> list[Projection]:
        with self.conn() as c:
            rows = c.execute(
                """select player_id, matchday, p_start, exp_minutes, xpts, xpts_captain,
                          value, xpts_high, xpts_low, components
                   from projections where matchday=%s""",
                (matchday,),
            ).fetchall()
        out: list[Projection] = []
        for r in rows:
            comp = r[9] if isinstance(r[9], dict) else (json.loads(r[9]) if r[9] else {})
            out.append(Projection(
                player_id=r[0], matchday=r[1], p_start=r[2], exp_minutes=r[3], xpts=r[4],
                xpts_captain=r[5], value=r[6], xpts_high=r[7], xpts_low=r[8], components=comp,
            ))
        return out

    def replace_my_squad(self, matchday: int, picks: list[SquadPick]) -> None:
        self._many(
            """insert into my_squad
               (matchday, player_id, is_starter, is_captain, is_vice, bench_order, purchase_price, updated_at)
               values (%s,%s,%s,%s,%s,%s,%s, now())""",
            [
                (matchday, s.player_id, s.is_starter, s.is_captain, s.is_vice,
                 s.bench_order, s.purchase_price)
                for s in picks
            ],
            atomic_delete="delete from my_squad where matchday=%s",
            delete_args=(matchday,),
        )

    def upsert_league_standings(self, league_id: str, entries: list[LeagueEntry]) -> None:
        self._many(
            """insert into league_standings
               (league_id, entry_id, manager_name, team_name, matchday, points,
                total_points, rank, prev_rank, squad, updated_at)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())
               on conflict (league_id, entry_id, matchday) do update set
                 manager_name=excluded.manager_name, team_name=excluded.team_name,
                 points=excluded.points, total_points=excluded.total_points,
                 rank=excluded.rank, prev_rank=excluded.prev_rank,
                 squad=excluded.squad, updated_at=now()""",
            [
                (league_id, e.entry_id, e.manager_name, e.team_name, e.matchday,
                 e.points, e.total_points, e.rank, e.prev_rank, json.dumps(e.squad))
                for e in entries
            ],
        )

    def update_league_points(self, league_id: str, matchday: int, entries: list[LeagueEntry]) -> None:
        """Points, totals and ranks onto `matchday`'s stored rows, squads kept."""
        self._many(
            """update league_standings set points=%s, total_points=%s, rank=%s, prev_rank=%s,
                 updated_at=now()
               where league_id=%s and entry_id=%s and matchday=%s""",
            [
                (e.points, e.total_points, e.rank, e.prev_rank, league_id, e.entry_id, matchday)
                for e in entries
            ],
        )

    def load_players(self) -> list[Player]:
        with self.conn() as c:
            rows = c.execute(
                """select uefa_player_id, name, team_id, position, price, uefa_total_points,
                          uefa_form, selected_pct, status_code, status_detail, fbref_id, understat_id
                   from players"""
            ).fetchall()
        return [
            Player(
                uefa_player_id=r[0], name=r[1], team_id=r[2], position=r[3], price=r[4],
                uefa_total_points=r[5], uefa_form=r[6], selected_pct=r[7], status_code=r[8],
                status_detail=r[9], fbref_id=r[10], understat_id=r[11],
            )
            for r in rows
        ]

    def load_teams(self) -> dict[int, Team]:
        with self.conn() as c:
            rows = c.execute(
                "select uefa_team_id, name, code, attack_rating, defence_rating from teams"
            ).fetchall()
        return {
            r[0]: Team(uefa_team_id=r[0], name=r[1], code=r[2], attack_rating=r[3], defence_rating=r[4])
            for r in rows
        }

    def load_fixtures(self, matchday: int | None = None) -> list[Fixture]:
        q = """select uefa_match_id, matchday, home_team_id, away_team_id, kickoff, status,
                      home_goals, away_goals, home_xg_est, away_xg_est from fixtures"""
        params: tuple = ()
        if matchday is not None:
            q += " where matchday=%s"
            params = (matchday,)
        with self.conn() as c:
            rows = c.execute(q, params).fetchall()
        return [
            Fixture(
                uefa_match_id=r[0], matchday=r[1], home_team_id=r[2], away_team_id=r[3],
                kickoff=r[4], status=r[5], home_goals=r[6], away_goals=r[7],
                home_xg_est=r[8], away_xg_est=r[9],
            )
            for r in rows
        ]

    def load_player_stats(self) -> dict[int, PlayerStat]:
        with self.conn() as c:
            rows = c.execute(
                """select player_id, scope, minutes, matches, npxg90, xag90, shots90, sca90, save_pct, source
                   from player_stats where scope in ('combined','domestic')"""
            ).fetchall()
        # prefer 'combined', fall back to 'domestic'
        out: dict[int, PlayerStat] = {}
        for r in rows:
            st = PlayerStat(
                player_id=r[0], scope=r[1], minutes=r[2], matches=r[3], npxg90=r[4],
                xag90=r[5], shots90=r[6], sca90=r[7], save_pct=r[8], source=r[9],
            )
            if r[0] not in out or st.scope == "combined":
                out[r[0]] = st
        return out

    def load_my_squad(self, matchday: int) -> list[SquadPick]:
        with self.conn() as c:
            rows = c.execute(
                """select player_id, is_starter, is_captain, is_vice, bench_order, purchase_price
                   from my_squad where matchday=%s""",
                (matchday,),
            ).fetchall()
        return [
            SquadPick(player_id=r[0], is_starter=r[1], is_captain=r[2], is_vice=r[3],
                      bench_order=r[4], purchase_price=r[5])
            for r in rows
        ]

    def load_squad_ids(self) -> dict[int, tuple[set[int], datetime]]:
        """matchday -> (the players in the squad saved for it, when it was saved)."""
        out: dict[int, tuple[set[int], datetime]] = {}
        with self.conn() as c:
            for md, pid, at in c.execute("select matchday, player_id, updated_at from my_squad"):
                out.setdefault(md, (set(), at))[0].add(pid)
        return out

    # ---- league state (leagues / entries / matchups / lineup / documents) ----

    _LEAGUE_COLS = (
        "name", "current_round", "deadline", "n_teams", "scoring", "regular_rounds",
        "playoff_rounds", "playoff_teams", "seeding_rule", "roster", "lineup_slots",
    )

    def upsert_league(self, sport: str, **fields: Any) -> None:
        """Create the league row if needed and update only the fields given."""
        unknown = set(fields) - set(self._LEAGUE_COLS)
        if unknown:
            raise ValueError(f"unknown league fields: {sorted(unknown)}")
        cols = list(fields)
        vals = [
            json.dumps(v) if c in ("roster", "lineup_slots") and v is not None else v
            for c, v in fields.items()
        ]
        insert_cols = ", ".join(["sport", *cols, "updated_at"])
        placeholders = ", ".join(["%s"] * (len(cols) + 1) + ["now()"])
        updates = ", ".join([f"{c}=excluded.{c}" for c in cols] + ["updated_at=now()"])
        with self.conn() as c:
            c.execute(
                f"""insert into leagues ({insert_cols}) values ({placeholders})
                    on conflict (sport) do update set {updates}""",
                (sport, *vals),
            )

    def replace_league_entries(self, sport: str, rows: list[dict]) -> None:
        """rows: {entry_id, name, is_mine, rank, total, points_for, points_against,
        wins, draws, losses}. Replaces the league's table atomically."""
        self.upsert_league(sport)
        self._many(
            """insert into league_entries
               (sport, entry_id, name, is_mine, rank, total, points_for, points_against,
                wins, draws, losses, updated_at)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())""",
            [
                (sport, str(r["entry_id"]), r.get("name") or "", bool(r.get("is_mine")),
                 r.get("rank"), r.get("total"), r.get("points_for"), r.get("points_against"),
                 r.get("wins"), r.get("draws"), r.get("losses"))
                for r in rows
                if r.get("entry_id") not in (None, "")
            ],
            atomic_delete="delete from league_entries where sport=%s",
            delete_args=(sport,),
        )

    def replace_matchups(self, sport: str, rows: list[dict]) -> None:
        """rows: {round, home_entry, away_entry, home_name, away_name, home_points,
        away_points, winner, finished}."""
        self.upsert_league(sport)
        seen: set[tuple] = set()
        values = []
        for r in rows:
            key = (int(r["round"]), str(r.get("home_entry") or ""), str(r.get("away_entry") or ""))
            if key in seen:
                continue
            seen.add(key)
            values.append((
                sport, *key, r.get("home_name") or "", r.get("away_name") or "",
                r.get("home_points"), r.get("away_points"), r.get("winner"),
                bool(r.get("finished")),
            ))
        self._many(
            """insert into matchups
               (sport, round, home_entry, away_entry, home_name, away_name, home_points,
                away_points, winner, finished)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            values,
            atomic_delete="delete from matchups where sport=%s",
            delete_args=(sport,),
        )

    def replace_my_lineup(self, sport: str, rows: list[dict]) -> None:
        """rows: {ext_id, position, starter, captain, vice, source}."""
        seen: set[str] = set()
        values = []
        for r in rows:
            ext = str(r["ext_id"])
            if ext in seen:
                continue
            seen.add(ext)
            values.append((
                sport, ext, r.get("position"), bool(r.get("starter")), bool(r.get("captain")),
                bool(r.get("vice")), r.get("source") or "",
            ))
        self._many(
            """insert into my_lineup (sport, ext_id, position, starter, captain, vice, source)
               values (%s,%s,%s,%s,%s,%s,%s)""",
            values,
            atomic_delete="delete from my_lineup where sport=%s",
            delete_args=(sport,),
        )

    def get_league(self, sport: str) -> dict | None:
        with self.conn() as c:
            cur = c.execute("select * from leagues where sport=%s", (sport,))
            row = cur.fetchone()
            return dict(zip([d.name for d in cur.description or []], row, strict=True)) if row else None

    def put_document(self, key: str, payload: Any) -> None:
        """Store a computed output (or remove it when payload is falsy)."""
        with self.conn() as c:
            if not payload:
                c.execute("delete from documents where key=%s", (key,))
                return
            c.execute(
                """insert into documents (key, payload, updated_at) values (%s, %s, now())
                   on conflict (key) do update set payload=excluded.payload, updated_at=now()""",
                (key, json.dumps(payload)),
            )

    # ---- model predictions (graded once the round is played) -----------------------

    def put_predictions(self, sport: str, round_: int, model: str, values: Mapping[str, float]) -> None:
        """Record or refresh a model's predictions for a round; graded rows are final."""
        if not values:
            return
        with self.conn() as c, c.cursor() as cur:
            cur.executemany(
                """insert into model_predictions (sport, round, ext_id, model, predicted, made_at)
                   values (%s, %s, %s, %s, %s, now())
                   on conflict (sport, round, ext_id, model) do update
                     set predicted = excluded.predicted, made_at = now()
                     where model_predictions.actual is null""",
                [(sport, round_, ext, model, float(v)) for ext, v in values.items()],
            )

    def predictions_age(self, sport: str, model: str) -> float | None:
        """Hours since the model last made any."""
        with self.conn() as c:
            row = c.execute("select extract(epoch from now() - max(made_at)) / 3600 from model_predictions "
                            "where sport=%s and model=%s", (sport, model)).fetchone()
        return float(row[0]) if row and row[0] is not None else None

    def predictions(self, sport: str, model: str, since: int) -> dict[int, dict[str, float]]:
        """{round: {ext_id: predicted}} for the rounds from `since` on."""
        with self.conn() as c:
            rows = c.execute(
                """select round, ext_id, predicted from model_predictions
                   where sport=%s and model=%s and round >= %s""",
                (sport, model, since),
            ).fetchall()
        out: dict[int, dict[str, float]] = {}
        for rnd, ext, points in rows:
            out.setdefault(int(rnd), {})[str(ext)] = float(points)
        return out

    def ungraded_rounds(self, sport: str, before: int) -> list[int]:
        with self.conn() as c:
            rows = c.execute(
                """select distinct round from model_predictions
                   where sport=%s and round < %s and actual is null order by round""",
                (sport, before),
            ).fetchall()
        return [int(r[0]) for r in rows]

    def grade_predictions(self, sport: str, round_: int, actual: Mapping[str, float],
                          *, missing_scored_nothing: bool = True) -> int:
        """Fill in what each player actually scored; returns rows graded.
        Someone missing from `actual` scored nothing, unless it only means his
        score isn't known: then his rows stay ungraded."""
        with self.conn() as c, c.cursor() as cur:
            cur.executemany(
                """update model_predictions set actual=%s
                   where sport=%s and round=%s and ext_id=%s and actual is null""",
                [(float(v), sport, round_, ext) for ext, v in actual.items()],
            )
            if missing_scored_nothing:
                c.execute(
                    "update model_predictions set actual=0 where sport=%s and round=%s and actual is null",
                    (sport, round_),
                )
            row = c.execute(
                "select count(*) from model_predictions where sport=%s and round=%s and actual is not null",
                (sport, round_),
            ).fetchone()
        return int(row[0]) if row else 0

    def get_document(self, key: str) -> Any:
        with self.conn() as c:
            row = c.execute("select payload from documents where key=%s", (key,)).fetchone()
        return row[0] if row else None

    def load_league_entries(self, sport: str) -> list[dict]:
        with self.conn() as c:
            cur = c.execute(
                """select entry_id, name, is_mine, rank, total, points_for, points_against,
                          wins, draws, losses
                   from league_entries where sport=%s order by rank nulls last, name""",
                (sport,),
            )
            cols = [d.name for d in cur.description or []]
            return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]

    # ---- run bookkeeping ----------------------------------------------------

    def start_run(self, stage: str = "start") -> int:
        with self.conn() as c:
            row = c.execute(
                "insert into ingest_runs (started_at, stage) values (now(), %s) returning id",
                (stage,),
            ).fetchone()
            assert row is not None
            rid = int(row[0])
            c.commit()
        return rid

    def finish_run(self, run_id: int, ok: bool, stage: str, notes: str = "") -> None:
        with self.conn() as c:
            c.execute(
                "update ingest_runs set finished_at=now(), ok=%s, stage=%s, notes=%s where id=%s",
                (ok, stage, notes[:2000], run_id),
            )
            c.commit()

    # ---- draft board -----------------------------------------------------

    def replace_draft_players(self, sport: str, rows: list) -> None:
        self._many(
            """insert into draft_players
               (sport, ext_id, name, team, positions, primary_pos, proj_points, adp,
                provider_rank, ecr_rank, ecr_tier, ecr_pos_rank, ecr_std, vbd, bye_week,
                injury_status, outlook, raw, updated_at)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())""",
            [
                (r.sport, r.ext_id, r.name, r.team, ",".join(r.positions), r.primary_pos,
                 r.proj_points, r.adp, r.provider_rank, r.ecr_rank, r.ecr_tier, r.ecr_pos_rank,
                 r.ecr_std, r.vbd, r.bye_week, r.injury_status, r.outlook,
                 json.dumps(_draft_raw(r)))
                for r in rows
            ],
            atomic_delete="delete from draft_players where sport=%s",
            delete_args=(sport,),
        )

    def replace_draft_picks(self, sport: str, picks: list[dict], source: str = "espn") -> None:
        self._many(
            """insert into draft_picks
               (sport, overall, round, pick_in_round, team_id, team_name, player_ext_id,
                is_mine, source, created_at)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s, now())""",
            [
                (sport, p["overall"], p.get("round", 0), p.get("pick_in_round", 0),
                 p.get("team_id", 0), p.get("team_name", ""), str(p["player_ext_id"]),
                 bool(p.get("is_mine")), p.get("source", source))
                for p in picks
            ],
            atomic_delete="delete from draft_picks where sport=%s and source=%s",
            delete_args=(sport, source),
        )


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _draft_raw(r: Any) -> dict[str, Any]:
    """Merge sport-specific extras (FPL Draft) into the raw JSON blob so no
    schema change is needed."""
    raw = dict(r.raw or {})
    for k in ("owner", "owner_name", "available", "set_piece", "next_opp", "next_fdr",
              "form", "minutes"):
        v = getattr(r, k, None)
        if v not in (None, "", 0, 0.0, False) or k in ("available",):
            raw[k] = v
    return raw
