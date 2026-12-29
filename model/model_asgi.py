"""The daily FPL model job's service on Vercel. Like the hourly sync's, it has no
web address: only Vercel's scheduler can call it. See fantasy/scheduled.py."""

from fantasy.scheduled import model_app as app

__all__ = ["app"]
