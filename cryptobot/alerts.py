"""Alerts for events that need a person: halts, emergency exits, order problems, failing cycles.

Every alert is appended to state/alerts.log (one JSON object per line) and written
to the bot log. If the environment variable CRYPTOBOT_ALERT_URL is set, the alert
is also POSTed there as JSON with a "text" field (which Slack-style incoming
webhooks and most push services accept). Nothing is sent anywhere else, and a
failed delivery never stops the bot.
"""
from __future__ import annotations

import json
import logging
import os
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("cryptobot")


def _post(url: str, payload: dict) -> None:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=10).close()


def send(level: str, title: str, detail: str = "", *, mode: str = "", directory: Path | None = None, post=None) -> dict:
    """level is 'critical', 'warning' or 'info'. Returns the alert record."""
    rec = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "level": level,
           "mode": mode, "title": title, "detail": detail}
    if directory is not None:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with (directory / "alerts.log").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
        except OSError:
            log.exception("could not write alerts.log")
    (log.error if level == "critical" else log.warning)("ALERT [%s] %s%s", level, title, f": {detail}" if detail else "")
    url = os.environ.get("CRYPTOBOT_ALERT_URL")
    if url:
        try:
            (post or _post)(url, {"text": f"[cryptobot {mode}] {level.upper()}: {title}" + (f" - {detail}" if detail else ""), **rec})
        except Exception as e:  # never let an alert channel break trading
            log.warning("could not deliver alert to CRYPTOBOT_ALERT_URL (%s)", e)
    return rec
