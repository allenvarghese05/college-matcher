"""Voice latency harness: inputs, cache breakpoint placement, style checks, report maths."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals import voice_latency as vl  # noqa: E402

from app.core.cost import cost_usd  # noqa: E402

# Recorded reply requests are gitignored (evals/recordings/); CI has none.
needs_recordings = pytest.mark.skipif(
    not any(vl.RECORDINGS.glob("stream-*.json")), reason="no recorded reply requests"
)


@needs_recordings
def test_conversations_load_in_turn_order() -> None:
    convs = vl.load_conversations()
    assert len(convs) >= 6
    for conv in convs:
        lengths = [len(r["messages"]) for r in conv]
        assert lengths == sorted(set(lengths))  # one request per turn, growing history
        assert all(r["messages"][-1]["role"] == "system" for r in conv)  # counselor note last


@needs_recordings
def test_pick_is_seeded() -> None:
    convs = vl.load_conversations()
    assert vl.pick(convs, 6, 10) == vl.pick(convs, 6, 10)
    assert all(len(c) <= 10 for c in vl.pick(convs, 6, 10))


def test_history_breakpoint_on_newest_user_message_only() -> None:
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "I like math"},
        {"role": "system", "content": "note"},
    ]
    out = vl.with_history_breakpoint(msgs)
    assert out[2]["content"] == [
        {"type": "text", "text": "I like math", "cache_control": {"type": "ephemeral"}}
    ]
    assert out[0]["content"] == "hi" and out[3]["content"] == "note"
    assert msgs[2]["content"] == "I like math"  # input untouched


def test_style_checks() -> None:
    s = vl.style("That sounds great! What do you like most about it?")
    assert s == {"words": 10, "over_40": False, "questions": 1, "symbols": False}
    assert vl.style("It costs $30k (a year).")["symbols"]
    assert vl.style("- one\n- two")["symbols"]
    assert vl.style(" ".join(["word"] * 41))["over_40"]


def test_pct_interpolates_and_skips_none() -> None:
    assert vl.pct([1, 2, 3, 4, None], 0.5) == 2.5
    assert vl.pct([None], 0.5) is None


def _row(conv: int, turn: int, arm: str, ms: float) -> dict:
    return {"conv": conv, "turn": turn, "arm": arm, "first_sentence_ms": ms, "first_text_ms": ms,
            "total_ms": ms * 2, "text": "Nice! What next?", "cost_usd": 0.001}  # fmt: skip


def test_paired_delta_and_report() -> None:
    rows = [_row(0, t, "sonnet", 2000) for t in range(3)]
    rows += [_row(0, 0, "haiku", 500), _row(0, 1, "haiku", 600), _row(0, 2, "haiku", 2500)]
    d, faster, n = vl.paired_delta(rows, "haiku", "first_sentence_ms")
    assert (d, faster, n) == (-1400, 2, 3)
    md = vl.render_report(rows, [{"arm": "haiku", "verdict": "same"}])
    assert "| haiku |" in md and "-1.40 s, 2/3" in md and "| haiku | 0 | 1 | 0 | 1 |" in md


def test_every_arm_model_has_a_price() -> None:
    for arm in vl.ARMS.values():
        assert cost_usd(arm.model, 1000, 100) > 0
    assert cost_usd("claude-haiku-5-5", 1_000_000, 0) == pytest.approx(0.10)


def test_committed_run_reports() -> None:
    run = vl.RUNS / "voice-latency-1"
    md = vl.render_report(
        vl.load_calls(run),
        [json.loads(x) for x in (run / "judge.jsonl").read_text().splitlines()],
    )
    for arm in json.loads((run / "meta.json").read_text())["arms"]:
        assert f"| {arm['name']} |" in md


def test_arm_voice_prompt_versions() -> None:
    from app.counselor.orchestrator import reply_system_prompt

    v1, v2 = vl.system_for(vl.ARMS["sonnet-v1"]), vl.system_for(vl.ARMS["sonnet-v2"])
    assert "about 40 words at most" in v1 and "under 35 words" in v2
    # voice-latency-1 arms stay pinned to the prompt that run used
    assert vl.system_for(vl.ARMS["sonnet"]) == v1 and vl.voice_version(vl.ARMS["haiku"]) == 1
    # every recorded arm ran with reply prompt v4, whatever the app has since moved to
    from app.counselor.prompts import load_prompt

    reply_v4 = load_prompt("counselor_reply", 4).text
    assert all(vl.system_for(a).startswith(reply_v4 + "\n\n") for a in vl.ARMS.values())
    unpinned = vl.Arm("x", "claude-sonnet-5-5")  # unpinned = exactly what the app sends
    assert vl.system_for(unpinned) == reply_system_prompt("voice")


def test_unknown_arm_names_are_rejected() -> None:
    assert vl._arm_names("sonnet-v1,sonnet-v2") == ["sonnet-v1", "sonnet-v2"]
    with pytest.raises(SystemExit, match="unknown arm"):
        vl._arm_names("sonnet-v1,sonet-v2")


def test_report_uses_the_runs_baseline() -> None:
    rows = [_row(0, t, "sonnet-v1", 2000) for t in range(2)]
    rows += [_row(0, 0, "sonnet-v2", 1000), _row(0, 1, "sonnet-v2", 1500)]
    md = vl.render_report(rows, baseline="sonnet-v1")
    assert "| sonnet-v1 |" in md and "-0.75 s, 2/2" in md
    assert vl.run_baseline(vl.RUNS / "voice-latency-1") == "sonnet"  # older run: default


def test_committed_length_run_matches_the_write_up() -> None:
    run = vl.RUNS / "voice-latency-2"
    assert vl.run_baseline(run) == "sonnet-v1"
    judge = [json.loads(x) for x in (run / "judge.jsonl").read_text().splitlines()]
    md = vl.render_report(vl.load_calls(run), judge, vl.run_baseline(run))
    assert "| sonnet-v2 | 26 | 6 | 25 | 57 |" in md and "| haiku-v2 | 30 | 4 | 23 | 57 |" in md
    assert "| sonnet-v2 | 34 / 37 | 5% |" in md and "| sonnet-v1 | 41 / 54 | 58% |" in md
