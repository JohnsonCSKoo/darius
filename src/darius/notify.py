"""Turn a query result into alert annotations and a Slack message."""

from __future__ import annotations

import datetime as dt


def _when(ts: int) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _sim(m: dict) -> str:
    """Raw similarity (0-1) for humans; the score against normal history decides the badge."""
    return f"{m.get('raw_score', m['score']):.2f}"


def annotations(result: dict) -> dict[str, str]:
    bg = f"{result.get('background_score', 0):.2f}"
    matches = result.get("matches") or []
    if not matches:
        return {"darius_match": "none", "darius_history_score": bg}
    top = matches[0]
    return {"darius_match": top["incident"], "darius_confident": str(bool(top.get("confident"))).lower(),
            "darius_similarity": _sim(top), "darius_score": f"{top['score']:.2f}", "darius_history_score": bg,
            "darius_title": top.get("title", ""), "darius_url": top.get("url", ""),
            "darius_matches": "; ".join(f"{m['incident']} {m.get('title') or '-'} ({_sim(m)})" for m in matches)}


def slack_text(alertname: str, result: dict) -> str:
    lines = [f"[FIRING] {result.get('service')} {alertname}"]
    matches = (result.get("matches") or [])[:3]
    if not matches:
        why = result.get("error") or "no labelled incident to compare with yet"
        return "\n".join(lines + [f"darius  {why}"])
    lines.append("darius  most similar past incidents" + ("" if result.get("confident") else " (none is a confident match)"))
    for m in matches:
        lines.append("  ".join(x for x in (f"  {_sim(m)}", m["incident"], m.get("title") or "-", m["service"],
                                          _when(m["matched_at"]), m.get("url"), "[confident]" if m.get("confident") else "") if x))
    lines.append(f"  {result.get('background_score', 0.0):.2f}  closest normal history")
    if not result.get("confident"):
        for u in result.get("unlabelled", [])[:1]:
            lines.append(f"  {u['score']:.2f}  unlabelled: {u['service']} at {_when(u['at'])}")
    return "\n".join(lines)
