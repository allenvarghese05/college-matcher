"""Conversation-level stats for one or more eval runs ($0, reads saved results only).

Counts what the headline report doesn't: how often the planner asked a clarify
question or academics, reply length, and replies where the counselor corrects
itself out loud ("Wait, that's two questions..."). The self-correction match is
a keyword heuristic; every hit is printed so it can be checked by hand.

    uv run python ../evals/conversation_stats.py live-20261202-text live-20261202-voice
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from pathlib import Path
from typing import Any

RESULTS_DIR = Path(__file__).resolve().parent / "results"

# Phrases about the reply itself. Loose ones ("actually, let me", "just one question",
# "sorry, I mean") were dropped: they match ordinary replies.
SELF_CORRECTION = re.compile(
    r"that['\u2019]?s (two|2|three|3) (questions|things)|two things in one"
    r"|keep it to one question|let me (just )?ask just one|scratch that"
    r"|let me rephrase|let me (re)?ask that|I asked (you )?(two|2) ",
    re.IGNORECASE,
)

# Shown when a reply call fails (orchestrator.REPLY_ERROR_MESSAGE); not a real reply.
REPLY_ERROR = "The counselor couldn't reply."


def load(run: str) -> list[dict[str, Any]]:
    run_dir = Path(run) if Path(run).is_dir() else RESULTS_DIR / run
    out = []
    for f in sorted(run_dir.glob("*.json")):
        if f.name in ("summary.json",):
            continue
        d = json.loads(f.read_text())
        turns = d.get("turns") if isinstance(d, dict) else None
        if isinstance(turns, list) and turns and isinstance(turns[0], dict):
            out.append(d)
    return out


def words(text: str) -> int:
    return len(text.split())


def stats(results: list[dict[str, Any]]) -> dict[str, Any]:
    replies = [t.get("counselor") or "" for r in results for t in r["turns"]]
    replies = [x for x in replies if x and not x.startswith(REPLY_ERROR)]
    lengths = [words(x) for x in replies]
    topics = [[t.get("next_topic") for t in r["turns"]] for r in results]
    clarify_sessions = [
        r["persona"] for r, ts in zip(results, topics, strict=True) if "clarify" in ts
    ]
    hits = [
        (r["persona"], t["idx"], t["counselor"])
        for r in results
        for t in r["turns"]
        if t.get("counselor") and SELF_CORRECTION.search(t["counselor"])
    ]
    return {
        "sessions": len(results),
        "source": {r.get("source", "chat") for r in results},
        "replies": len(replies),
        "words_median": statistics.median(lengths) if lengths else 0,
        "over_40": sum(n > 40 for n in lengths) / len(lengths) if lengths else 0.0,
        "clarify_turns": sum(ts.count("clarify") for ts in topics),
        "clarify_sessions": clarify_sessions,
        "academics_sessions": sum("academics" in ts for ts in topics),
        "ready": sum(r.get("ready_turn") is not None for r in results),
        "self_corrections": hits,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("runs", nargs="+")
    a = ap.parse_args(argv)
    for run in a.runs:
        s = stats(load(run))
        print(f"## {run}  (source {', '.join(sorted(s['source']))})")
        print(f"sessions {s['sessions']}, reached recommendations {s['ready']}")
        print(f"replies {s['replies']}, median words {s['words_median']}, "
              f"over 40 words {s['over_40']:.0%}")  # fmt: skip
        print(f"academics planned in {s['academics_sessions']} sessions")
        who = sorted(set(s["clarify_sessions"]))
        print(f"clarify planned on {s['clarify_turns']} turns in {len(who)} sessions {who}")
        n = len(s["self_corrections"])
        print(f"self-correction candidates (keyword match, check each by hand): {n}")
        for persona, idx, text in s["self_corrections"]:
            print(f"  - {persona} turn {idx}: {text}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
