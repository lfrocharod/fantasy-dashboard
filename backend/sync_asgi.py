"""The scheduled sync's own service on Vercel (`sync` in vercel.json). It has no
web address: only Vercel's scheduler can call it. See src/fantasy/scheduled.py."""

from fantasy.scheduled import app

__all__ = ["app"]
