"""Alert details kept with incidents.

The labels of an alert are stored so they can be used later; nothing scores with them yet.
They can hold anything people put in labels, so they stay in the data directory: they are
never sent to Slack or put in annotations, and their size is bounded here.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re

MAX_LABELS, MAX_NAME, MAX_VALUE, MAX_TOTAL = 40, 64, 256, 4096       # labels per alert, characters
MAX_RECENT = 500            # alerts remembered until an incident is labelled
MAX_PER_INCIDENT = 10
BEFORE_S = 900              # an alert this long before the labelled start still belongs to the incident


def to_epoch(s: str) -> int:
    """Unix seconds, or an ISO time (UTC when it names no zone, any number of decimals)."""
    s = str(s).strip()
    if s.isdigit():
        return int(s)
    s = re.sub(r"\.(\d+)", lambda m: "." + (m[1] + "000000")[:6], s.replace("Z", "+00:00"))
    d = dt.datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return int(d.timestamp())


def clean_labels(labels) -> dict[str, str]:
    out, left = {}, MAX_TOTAL
    for k, v in sorted((str(k), str(v)) for k, v in (labels or {}).items()) if isinstance(labels, dict) else ():
        k, v = k[:MAX_NAME], v[:MAX_VALUE]
        if len(out) >= MAX_LABELS or len(k) + len(v) > left:
            break
        out[k] = v
        left -= len(k) + len(v)
    return out


def capture(alert: dict, now: int | None = None) -> dict:
    """What is kept of one Alertmanager alert. `now` stands in for a missing or broken startsAt."""
    labels = alert.get("labels") if isinstance(alert.get("labels"), dict) else {}
    try:
        starts = to_epoch(alert["startsAt"])
    except (KeyError, ValueError, TypeError, OverflowError):
        starts = now
    return {"alertname": str(labels.get("alertname", ""))[:MAX_VALUE], "severity": str(labels.get("severity", ""))[:MAX_VALUE],
            "startsAt": starts, "labels": clean_labels(labels)}


def occurrence_id(alert: dict, start: int) -> str:
    """One id per firing: Alertmanager's fingerprint names the label set, so every occurrence
    of a recurring alert shares it."""
    fp = alert.get("fingerprint")
    if not fp:
        fp = hashlib.blake2b(json.dumps(alert.get("labels", {}), sort_keys=True).encode(), digest_size=8).hexdigest()
    return f"{fp}-{start}"
