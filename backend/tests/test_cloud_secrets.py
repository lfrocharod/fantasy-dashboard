"""`fantasy cloud-secrets`: signs in before it saves, stops at anything odd, and
never shows a value."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
import pytest

from fantasy import cloud_secrets as C
from test_cloud_sync import sync_login  # noqa: F401 - a fixture

HOME = {"DATABASE_URL": "postgresql://owner:hunter2@db.example:5432/fantasy?sslmode=require",
        "WEB_CRYPTO_KEY": "sekret-key", "NTFY_TOPIC": "sekret-topic"}
MAIN = '{"branch_policies": [{"name": "main"}]}'


class Terminal:
    """A person, their env file, and a `gh` that writes down what it's given."""

    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp, self.said = tmp, list[str]()
        self.env = dict(HOME)
        self.policies = MAIN
        self.refuses = "nothing"
        monkeypatch.setenv("PATH", f"{tmp}:{os.environ['PATH']}")

    def run(self, *answers: str, to: C.Target = C.LEAGUES) -> int:
        (self.tmp / "env").write_text("# mine\n" + "".join(f"{k}={v}\n" for k, v in self.env.items()))
        (self.tmp / "policies").write_text(self.policies)
        (self.tmp / "gh").write_text(
            f'#!/bin/sh\ncd "{self.tmp}"\necho "$*" >> args\n[ "$1" = api ] && exec cat policies\n'
            f'[ "$3" = "{self.refuses}" ] && exit 1\ncat > "saved.$3"\n')
        (self.tmp / "gh").chmod(0o755)
        left = list(answers)
        return C.run(str(self.tmp / "env"), to, ask=lambda _q: left.pop(0), say=self.said.append)

    @property
    def saved(self) -> dict[str, str]:
        return {f.suffix[1:]: f.read_text() for f in self.tmp.glob("saved.*")}

    def clean(self, *more: str) -> str:
        """All it said, having checked that no value is in it or on a command line."""
        args = self.tmp / "args"
        text = "\n".join(self.said) + (args.read_text() if args.exists() else "")
        for secret in ("hunter2", "sekret", "db.example", *more):
            assert secret not in text
        return text


@pytest.fixture
def terminal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Terminal:
    monkeypatch.setattr(C, "try_login", lambda _url, _to: None)
    return Terminal(tmp_path, monkeypatch)


def test_it_saves_each_value_under_its_name(terminal: Terminal) -> None:
    assert terminal.run("p@ss/word", "https://hc.example/ping") == 0
    assert terminal.saved == {
        "DATABASE_URL": "postgresql://fantasy_sync:p%40ss%2Fword@db.example:5432/fantasy?sslmode=require",
        "WEB_CRYPTO_KEY": "sekret-key", "NTFY_TOPIC": "sekret-topic", "HEALTHCHECK_URL": "https://hc.example/ping"}
    assert "--env cloud-sync --repo lfrocharod/fantasy-dashboard" in terminal.clean("p@ss", "p%40ss", "hc.example")


def test_the_ping_address_is_optional(terminal: Terminal) -> None:
    assert terminal.run("pw", "") == 0 and "HEALTHCHECK_URL" not in terminal.saved


def test_the_champions_league_gets_its_own_and_no_key(terminal: Terminal) -> None:
    assert terminal.run("pw", to=C.UCL) == 0
    assert terminal.saved == {
        "DATABASE_URL": "postgresql://fantasy_sync_ucl:pw@db.example:5432/fantasy?sslmode=require",
        "NTFY_TOPIC": "sekret-topic"}
    assert "--env cloud-sync-ucl --repo" in terminal.clean()


@pytest.mark.parametrize(("name", "value", "why"), [
    ("WEB_CRYPTO_KEY", "", "is empty"),
    ("NTFY_TOPIC", '"sekret-topic"', "has quotes"),
    ("DATABASE_URL", "'postgresql://a:hunter2@db.example/x'", "has quotes"),
    ("DATABASE_URL", "sqlite:///x", "isn't a postgresql://"),
])
def test_an_odd_value_stops_it(terminal: Terminal, name: str, value: str, why: str) -> None:
    terminal.env[name] = value
    assert terminal.run("pw", "") == 1
    said = terminal.clean()
    assert name in said and why in said and "Nothing was saved" in said and terminal.saved == {}


@pytest.mark.parametrize("password", ["", "  ", "'quoted'", "two words"])
def test_an_odd_password_stops_it(terminal: Terminal, password: str) -> None:
    assert terminal.run(password, "") == 1 and terminal.saved == {}
    terminal.clean("quoted'", "two words")


def test_the_environment_must_be_for_main_only(terminal: Terminal) -> None:
    terminal.policies = '{"branch_policies": [{"name": "main"}, {"name": "*"}]}'
    assert terminal.run("pw", "") == 1 and terminal.saved == {}


def test_it_says_what_was_saved_if_github_stops_halfway(terminal: Terminal) -> None:
    terminal.refuses = "NTFY_TOPIC"
    assert terminal.run("pw", "") == 1
    assert "Saved before that: DATABASE_URL, WEB_CRYPTO_KEY." in terminal.clean()


def test_a_wrong_password_saves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = Terminal(tmp_path, monkeypatch)
    t.env["DATABASE_URL"] = "postgresql://owner:hunter2@127.0.0.1:1/sekret"
    assert t.run("pw", "") == 1 and t.saved == {}
    assert "Couldn't sign in" in t.clean("127.0.0.1")


@pytest.mark.db
def test_it_signs_in_as_the_real_login(sync_login: str, migrated_db: str) -> None:  # noqa: F811
    C.try_login(sync_login, C.LEAGUES)
    with pytest.raises(C.Stop, match="isn't the restricted"):
        C.try_login(migrated_db, C.LEAGUES)  # the owner's own login must never be saved
    u = urlsplit(migrated_db)
    assert urlsplit(C.restricted(migrated_db, "me", "x")).hostname == u.hostname
    with psycopg.connect(migrated_db, autocommit=True) as c:
        c.execute("revoke usage on sequence draft_picks_id_seq from fantasy_sync")
    with pytest.raises(C.Stop, match="draft_picks counter"):
        C.try_login(sync_login, C.LEAGUES)
