"""Error text in the jobs' logs.

At home a failing sync logs the whole error. This repository is public, so
anything a sync prints on a GitHub runner is public too, and an error's message
can quote what it was working on: a request's address (with the league id), a
database host, a row. There, only the error's type and where it happened are
printed. GitHub sets GITHUB_ACTIONS on its own runners, so nothing has to be
switched on for this. A sync on Vercel (scheduled.py) keeps the same rule.
"""

from __future__ import annotations

import os
import sys
import traceback
from types import TracebackType


def public() -> bool:
    return os.environ.get("GITHUB_ACTIONS", "").lower() == "true" or bool(os.environ.get("VERCEL"))


def reason(e: BaseException) -> str:
    """Why something failed, for a log line."""
    return f"{type(e).__name__} (details withheld: public log)" if public() else str(e)


def _where(e: BaseException) -> str:
    frames = traceback.extract_tb(e.__traceback__)
    return " > ".join(f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in frames)


def print_exception(e: BaseException) -> None:
    """The traceback; on a public runner, types and places without messages."""
    if not public():
        traceback.print_exception(e)
        return
    seen: BaseException | None = e
    while seen is not None:
        print(f"{type(seen).__name__} at {_where(seen) or 'unknown'}", file=sys.stderr, flush=True)
        seen = seen.__cause__ or (None if seen.__suppress_context__ else seen.__context__)


def install() -> None:
    """Give an error nothing caught the same treatment."""
    if not public():
        return

    def hook(_t: type[BaseException], e: BaseException, _tb: TracebackType | None) -> None:
        print_exception(e)

    sys.excepthook = hook
