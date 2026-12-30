"""Opt-in push notifications for time-sensitive matchday events.

Set one of these in the environment (the home runner reads
~/.config/fantasy-dashboard/env):

  * ``NTFY_TOPIC``    — an ntfy.sh topic; a POST to https://ntfy.sh/<topic>
                        arrives as a phone push if you've subscribed in the app.
  * ``NTFY_URL``      — full base URL for a self-hosted ntfy (``NTFY_TOPIC`` still
                        names the topic).
  * ``ALERT_WEBHOOK`` — any URL; receives ``{"title": ..., "text": ...}`` JSON.

No dependency on the rest of the package — best-effort, never raises.
"""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Sequence
from typing import Any


def _post(url: str, data: bytes, headers: dict[str, str], timeout: float = 8.0) -> bool:
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return 200 <= r.status < 300
    except Exception:  # noqa: BLE001
        return False


def configured() -> bool:
    return bool(os.environ.get("NTFY_TOPIC") or os.environ.get("ALERT_WEBHOOK"))


def post_button(label: str, url: str, body: dict[str, str]) -> dict[str, Any]:
    """A button that sends `body` when it's pressed, and then clears the message."""
    return {"action": "http", "label": label, "url": url, "method": "POST", "clear": True,
            "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}


def open_button(label: str, url: str) -> dict[str, Any]:
    return {"action": "view", "label": label, "url": url}


def notify(title: str, text: str, tags: str = "soccer", buttons: Sequence[dict[str, Any]] = (),
           click: str | None = None) -> bool:
    """Send `title`/`text` to whichever channel is configured. Returns True if a
    channel was configured and accepted it. `buttons` (three at most) and `click`,
    the page a tap opens: ntfy only."""
    topic = os.environ.get("NTFY_TOPIC")
    webhook = os.environ.get("ALERT_WEBHOOK")
    sent = False
    if topic:
        base = (os.environ.get("NTFY_URL") or "https://ntfy.sh").rstrip("/")
        sent = (_post(base, json.dumps({
            "topic": topic, "title": title, "message": text, "tags": tags.split(","), "actions": list(buttons),
            **({"click": click} if click else {}),
        }).encode("utf-8"), {"Content-Type": "application/json"}) if buttons or click or not title.isascii() else _post(
            f"{base}/{topic}",
            text.encode("utf-8"),
            {"Title": title, "Tags": tags, "Priority": "default"},
        )) or sent
    if webhook:
        sent = _post(
            webhook,
            json.dumps({"title": title, "text": text}).encode("utf-8"),
            {"Content-Type": "application/json"},
        ) or sent
    return sent
