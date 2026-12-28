"""Give a cloud sync its secrets: `fantasy cloud-secrets` (docs/cloud-sync.md),
or with `--ucl` the Champions League's (docs/cloud-sync-ucl.md).

Reads the home machine's own values, asks for the database login's password,
and signs in with it before anything is saved, so a typo is caught here and not
in a failed run tomorrow. Values go to `gh` through its standard input: they are
never printed, and never on a command line another program could read.
"""

from __future__ import annotations

import getpass
import json
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg

REPO = "lfrocharod/fantasy-dashboard"
ENV_FILE = "~/.config/fantasy-dashboard/env"


@dataclass(frozen=True)
class Target:
    environment: str
    login: str
    from_home: tuple[str, ...]
    hidden: str  # settings this login must not see
    rights: tuple[tuple[str, str], ...]  # what its sync needs: (name, test)
    switch: str
    doc: str
    pings: bool = False


ADVICE = ("the advice_log table", "has_table_privilege('advice_log', 'insert')")
LEAGUES = Target(
    "cloud-sync", "fantasy_sync", ("DATABASE_URL", "WEB_CRYPTO_KEY", "NTFY_TOPIC"), "key not like 'draft.%'",
    (("the draft_picks counter", "has_sequence_privilege('draft_picks_id_seq', 'usage')"), ADVICE),
    "CLOUD_SYNC", "docs/cloud-sync.md", pings=True)
UCL = Target(
    "cloud-sync-ucl", "fantasy_sync_ucl", ("DATABASE_URL", "NTFY_TOPIC"),
    "key like 'draft.%' or key like 'ucl.uefa%'", (ADVICE,), "CLOUD_SYNC_UCL", "docs/cloud-sync-ucl.md")


class Stop(Exception):  # noqa: N818 - an answer for a person, not an error
    """Said to the person at the terminal; never holds a value."""


def check(name: str, value: str) -> str:
    if not value:
        raise Stop(f"{name} is empty.")
    if value[0] in "\"'" or value[-1] in "\"'":
        raise Stop(f"{name} has quotes around it. Remove them and try again.")
    if re.search(r"\s", value):
        raise Stop(f"{name} has a space or line break in it.")
    return value


def home_values(path: Path, names: tuple[str, ...]) -> dict[str, str]:
    """As written, quotes and all: the loader the syncs use would hide them."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        raise Stop(f"Can't read {path}. Is this the home machine?") from None
    found = dict(x.split("=", 1) for x in lines if "=" in x and not x.startswith("#"))
    return {k: check(f"{k} in {path}", found.get(k, "")) for k in names}


def restricted(url: str, login: str, password: str) -> str:
    """The same database, signed in to as the restricted login."""
    u = urlsplit(url)
    if u.scheme not in ("postgres", "postgresql") or "@" not in u.netloc:
        raise Stop("DATABASE_URL isn't a postgresql:// address with a login in it.")
    return urlunsplit(u._replace(netloc=f"{login}:{quote(password, safe='')}@{u.netloc.rpartition('@')[2]}"))


def try_login(url: str, to: Target) -> None:
    try:
        with psycopg.connect(url, connect_timeout=15, prepare_threshold=None) as c:
            who = c.execute("select current_user").fetchone()
            logins = c.execute(f"select count(*) from settings where {to.hidden}").fetchone()
            missing = [name for name, test in to.rights
                       if c.execute(f"select {test}").fetchone() != (True,)]
    except psycopg.OperationalError:
        # (its message can name the server)
        raise Stop(f"Couldn't sign in to the database as {to.login}. Check the password, that you set it in "
                   "Neon, and that this machine is online.") from None
    except psycopg.Error as e:
        raise Stop(f"Signed in, but {to.login} isn't set up as expected ({type(e).__name__}).") from None
    if who != (to.login,) or logins != (0,):
        raise Stop(f"That login isn't the restricted {to.login} one.")
    if missing:
        raise Stop(f"{to.login} can't use {' or '.join(missing)} yet: see {to.doc}.")


def gh(*args: str, stdin: str = "") -> str | None:
    """`gh`'s output, or None if it failed."""
    try:
        done = subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def check_environment(to: Target) -> None:
    """The secrets' place exists, and only `main` can use it."""
    got = gh("api", f"repos/{REPO}/environments/{to.environment}/deployment-branch-policies")
    if got is None:
        raise Stop(f"GitHub didn't show the {to.environment} environment. Run `gh auth login`, or create it "
                   f"({to.doc}).")
    if [p.get("name") for p in json.loads(got).get("branch_policies", [])] != ["main"]:
        raise Stop(f"The {to.environment} environment isn't limited to the main branch.")


def run(env_file: str | None, to: Target = LEAGUES, ask: Callable[[str], str] = getpass.getpass,
        say: Callable[[str], None] = print) -> int:
    saved: list[str] = []
    try:
        secrets = home_values(Path(env_file or ENV_FILE).expanduser(), to.from_home)
        check_environment(to)
        password = check("The password", ask(f"Password you set for {to.login} (typing stays hidden): ").strip())
        secrets["DATABASE_URL"] = restricted(secrets["DATABASE_URL"], to.login, password)
        try_login(secrets["DATABASE_URL"], to)
        say(f"✓ signed in to the database as {to.login}")
        ping = to.pings and ask("Healthchecks.io ping URL, or just Enter to skip (typing stays hidden): ").strip()
        if ping:
            if not check("The ping URL", ping).startswith("https://"):
                raise Stop("The ping URL should start with https://")
            secrets["HEALTHCHECK_URL"] = ping
        for name, value in secrets.items():
            if gh("secret", "set", name, "--env", to.environment, "--repo", REPO, stdin=value) is None:
                raise Stop(f"GitHub didn't accept {name}. Run this again.")
            saved.append(name)
            say(f"✓ {name} saved")
    except Stop as e:
        say(f"✗ {e}")
        say(f"Saved before that: {', '.join(saved)}." if saved else "Nothing was saved.")
        return 1
    say(f"All set. The cloud sync is on only while {to.switch} is 1 ({to.doc}).")
    return 0


def main(env_file: str | None, ucl: bool = False) -> int:
    try:
        return run(env_file or os.environ.get("FANTASY_ENV_FILE"), UCL if ucl else LEAGUES)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Nothing more was saved.")
        return 1
