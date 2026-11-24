"""Turn a query result into alert annotations and a Slack message."""

from __future__ import annotations

import datetime as dt


def _when(ts: int) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def annotations(result: dict) -> dict[str, str]:
    if result.get("novel", True) or not result.get("matches"):
        return {"darius_match": "none", "darius_best_score": f"{result.get('best_score', 0):.2f}"}
    top = result["matches"][0]
    return {"darius_match": top["incident"], "darius_score": f"{top['score']:.2f}",
            "darius_title": top.get("title", ""), "darius_url": top.get("url", "")}


def slack_text(alertname: str, result: dict) -> str:
    head = f"[FIRING] {result.get('service')} {alertname}"
    matches = [m for m in result.get("matches", []) if m.get("above_threshold")]
    if not matches:
        lines = [head, f"darius  no confident match (best {result.get('best_score', 0):.2f}) - may be new"]
        for m in result.get("matches", [])[:1]:
            lines.append(f"        closest: {m['incident']}  {m.get('title') or '-'}  {m['service']}  "
                         f"{_when(m['matched_at'])}  ({m['score']:.2f}, below threshold)")
        for u in result.get("unlabelled", [])[:1]:
            lines.append(f"        similar unlabelled history: {u['service']} at {_when(u['at'])} ({u['score']:.2f})")
        return "\n".join(lines)
    lines = [head]
    for i, m in enumerate(matches[:3]):
        prefix = "darius" if i == 0 else "      "
        link = f"  {m['url']}" if m.get("url") else ""
        lines.append(f"{prefix}  {m['score']:.2f}  {m['incident']}  {m.get('title') or '-'}  "
                     f"{m['service']}  {_when(m['matched_at'])}{link}")
    return "\n".join(lines)
