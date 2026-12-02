"""Eval runner end to end (fake Anthropic transport, scripted simulator), budget guard,
and the Ollama / Claude simulator backends' record/replay."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.common import load_persona  # noqa: E402
from evals.fake_counselor import FakeCounselorAnthropic  # noqa: E402
from evals.run import (  # noqa: E402
    EST_COST_PER_RECOMMEND,
    EST_COST_PER_TURN,
    BudgetExceeded,
    CostMeter,
    RunConfig,
    estimate_cost,
    run,
)
from evals.simulator import ClaudeSimulator, OllamaSimulator  # noqa: E402

from app.core.llm import LLMClient, ReplayMissError  # noqa: E402
from app.db.session import get_sessionmaker  # noqa: E402
from app.retrieval.embedder import FakeEmbedder  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PERSONAS = "maya-oh,zoe-co"


def _cfg(tmp: Path, mode: str, run_id: str, **kw: object) -> RunConfig:
    base: dict[str, object] = dict(
        mode=mode,
        sim="scripted",
        personas=PERSONAS,
        cassette_dir=tmp / "cassettes",
        out_dir=tmp / "results",
        run_id=run_id,
    )
    base.update(kw)
    return RunConfig(**base)  # type: ignore[arg-type]


def test_cost_meter_and_estimate() -> None:
    m = CostMeter(limit_usd=0.05)
    m.add(0.02)
    m.add(0.02, kind="sim")
    assert m.counselor_usd == 0.02 and m.sim_usd == 0.02
    with pytest.raises(BudgetExceeded):
        m.check(upcoming_usd=0.13)
    with pytest.raises(BudgetExceeded):
        m.add(0.02)
    assert CostMeter().check(1e9) is None  # no limit
    est = estimate_cost(36, "ollama", turns=9)
    per_session = 9 * EST_COST_PER_TURN + EST_COST_PER_RECOMMEND
    assert est["per_session_usd"] == pytest.approx(per_session)
    assert est["total_usd"] == pytest.approx(36 * per_session)


@pytest.mark.usefixtures("loaded_db")
async def test_record_then_replay_is_identical(tmp_path: Path) -> None:
    sm, emb = get_sessionmaker(), FakeEmbedder()
    rec = await run(
        _cfg(tmp_path, "record", "rec", transport="fake"), sessionmaker=sm, embedder=emb
    )
    assert rec.summary["statuses"] == {"ok": 2}
    assert (tmp_path / "cassettes" / "provenance.json").exists()
    rep = await run(_cfg(tmp_path, "replay", "rep"), sessionmaker=sm, embedder=emb)
    assert rep.summary["statuses"] == {"ok": 2}
    assert rep.summary["cassette_provenance"]["transport"] == "fake"
    for a, b in zip(rec.results, rep.results, strict=True):
        assert a["transcript"] == b["transcript"]
        assert a["final_profile"] == b["final_profile"]
        assert [r["unitid"] for r in a["recommendations"]] == [
            r["unitid"] for r in b["recommendations"]
        ]
        assert a["totals"]["cost_usd"] == pytest.approx(b["totals"]["cost_usd"])
        assert b["groundedness"]["groundedness"] == 1.0 and b["groundedness"]["n_claims"] > 0
        assert b["hallucinated_schools"] == 0
        t0 = b["turns"][0]
        assert set(t0["stages"]) >= {"extract", "reply_total"} and t0["next_topic"]
        assert {"retrieve", "recommend", "groundedness"} <= set(b["recommend_stages"])
        assert b["guard"]["multi_leaks"] == 0 and b["guard"]["character_breaks"] == 0
    retrieval = json.loads((rep.run_dir / "retrieval.json").read_text())
    assert set(retrieval["personas"]) == {"maya-oh", "zoe-co"}
    entry = retrieval["personas"]["maya-oh"]
    assert set(entry["gold"]) == set(retrieval["modes"]) == {"sql_only", "hybrid", "hybrid_rerank"}
    assert "hybrid_riasec_rerank" in retrieval["not_implemented"]
    assert all(len(v) <= 10 for v in entry["e2e"].values())
    files = {p.name for p in rep.run_dir.iterdir()}
    assert {"maya-oh.json", "zoe-co.json", "summary.json", "retrieval.json"} <= files


@pytest.mark.usefixtures("loaded_db")
async def test_replay_miss_marks_persona_error(tmp_path: Path) -> None:
    res = await run(
        _cfg(tmp_path, "replay", "miss", personas="maya-oh", skip_retrieval=True),
        sessionmaker=get_sessionmaker(),
        embedder=FakeEmbedder(),
    )
    assert res.summary["statuses"] == {"error": 1}
    assert "replay miss" in res.results[0]["error"]


@pytest.mark.usefixtures("loaded_db")
async def test_budget_guard_aborts_live_run(tmp_path: Path) -> None:
    res = await run(
        _cfg(
            tmp_path, "live", "budget", max_cost_usd=0.02, skip_retrieval=True, est_turn_usd=0.012
        ),
        sessionmaker=get_sessionmaker(),
        anthropic_client=FakeCounselorAnthropic(),
        embedder=FakeEmbedder(),
    )
    s = res.summary
    assert s["aborted"] and "budget guard" in s["aborted"]
    # the next turn's estimate is reserved before it runs, so the cap is never crossed
    assert 0 < s["cost_usd"] <= 0.02
    assert json.loads((res.run_dir / "summary.json").read_text())["aborted"] == s["aborted"]


@pytest.mark.usefixtures("loaded_db")
async def test_budget_guard_reservations_with_concurrency(tmp_path: Path) -> None:
    """Two personas in parallel under a $0.15 cap (the full run costs ~$0.22 with the
    fake). Each task reserves its next step (turn ~$0.015, Opus $0.13) where the other
    can see it, so the run aborts without the total ever crossing the cap."""
    res = await run(
        _cfg(
            tmp_path,
            "live",
            "conc",
            transport="fake",
            concurrency=2,
            max_cost_usd=0.15,
            est_turn_usd=0.015,
            skip_retrieval=True,
        ),
        sessionmaker=get_sessionmaker(),
        embedder=FakeEmbedder(),
    )
    s = res.summary
    assert s["aborted"] and "budget guard" in s["aborted"]
    assert 0 < s["cost_usd"] <= 0.15


def test_cost_meter_reservations_are_shared() -> None:
    m = CostMeter(limit_usd=0.20)
    a = m.reserve(0.13)  # persona A about to call Opus
    with pytest.raises(BudgetExceeded):
        m.reserve(0.13)  # persona B sees A's reservation
    m.settle(a, 0.05)  # A's actual cost was lower
    assert m.reserved_usd == 0 and m.total_usd == 0.05
    b = m.reserve(0.13)
    m.release(b)
    assert m.reserved_usd == 0


async def test_refuses_non_test_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(
        get_settings(), "DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5433/matcher"
    )
    with pytest.raises(SystemExit, match="allow-dev-db"):
        await run(_cfg(tmp_path, "replay", "dev"))


async def test_ollama_simulator_record_and_replay(tmp_path: Path) -> None:
    persona = load_persona(REPO / "evals" / "personas" / "maya-oh.yaml")
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": 'Student: "idk, art stuff?"'},
                "prompt_eval_count": 300,
                "eval_count": 6,
            },
        )

    sim = OllamaSimulator(
        persona, mode="record", cassette_dir=tmp_path, transport=httpx.MockTransport(handler)
    )
    first = await sim.opening()
    assert first.text == "idk, art stuff?" and first.input_tokens == 300
    body = seen[0]
    assert body["model"] == "qwen2.5:7b-instruct" and body["stream"] is False
    system = body["messages"][0]["content"]  # type: ignore[index]
    assert "edge_cases" not in system and "articulateness" not in system
    assert len(list(tmp_path.glob("ollama-*.json"))) == 1

    live_dir = tmp_path / "live"
    live = OllamaSimulator(
        persona, mode="live", cassette_dir=live_dir, transport=httpx.MockTransport(handler)
    )
    await live.opening()
    assert len(list(live_dir.glob("ollama-*.json"))) == 1  # live runs are cached too

    replay = OllamaSimulator(persona, mode="replay", cassette_dir=tmp_path)
    assert (await replay.opening()).text == "idk, art stuff?"
    with pytest.raises(ReplayMissError):
        await replay.reply("What's your GPA?")


async def test_claude_simulator_records_cost_and_replays(tmp_path: Path) -> None:
    persona = load_persona(REPO / "evals" / "personas" / "maya-oh.yaml")
    llm = LLMClient(mode="record", cassette_dir=tmp_path, anthropic_client=FakeCounselorAnthropic())
    sim = ClaudeSimulator(persona, llm)
    t = await sim.opening()
    assert t.text and t.cost_usd > 0
    replay = ClaudeSimulator(persona, LLMClient(mode="replay", cassette_dir=tmp_path))
    assert (await replay.opening()).text == t.text


@pytest.mark.usefixtures("loaded_db")
async def test_voice_source_runs_every_turn_as_voice(tmp_path: Path) -> None:
    import uuid

    from evals.run import config_from_args, parse_args
    from sqlalchemy import select

    from app.db.models import ChatSession, Turn

    assert config_from_args(parse_args([])).source == "chat"
    assert config_from_args(parse_args(["--source", "voice"])).source == "voice"
    sm = get_sessionmaker()
    res = await run(
        _cfg(tmp_path, "record", "voice", personas="maya-oh", transport="fake",
             skip_retrieval=True, source="voice"),
        sessionmaker=sm,
        embedder=FakeEmbedder(),
    )  # fmt: skip
    r = res.results[0]
    assert res.summary["statuses"] == {"ok": 1} and r["source"] == "voice"
    sid = uuid.UUID(r["session_id"])
    async with sm() as db:
        assert (await db.get(ChatSession, sid)).mode == "voice"  # type: ignore[union-attr]
        sources = (await db.scalars(select(Turn.source).where(Turn.session_id == sid))).all()
    assert sources and set(sources) == {"voice"}


REAL_SLIPS = [  # the three self-corrections in voice-latency-3 (docs/voice_latency.md section 7)
    "what's your role on the team? Wait, that's two questions. Let me say it one way: x?",
    "proud of? Wait, that's two questions. Let me ask just one: what's your role?",
    "the SAT or ACT? Hmm, that's two things in one. Better to keep it to one question.",
]
NOT_SLIPS = [
    "Wait, you built a drone? That's awesome.",
    "Actually, let me tell you what I see so far.",
    "Just one question before I pull your matches: what state are you in?",
    "We can take this one question at a time.",
    "Sorry, I meant the West Coast schools.",
    "Let me ask one more thing: what size school feels right?",
]


def test_self_correction_pattern_on_real_slips_and_ordinary_replies() -> None:
    from evals.conversation_stats import SELF_CORRECTION

    assert all(SELF_CORRECTION.search(x) for x in REAL_SLIPS)
    assert not any(SELF_CORRECTION.search(x) for x in NOT_SLIPS)
    calls = (REPO / "evals/voice_latency/voice-latency-3/calls.jsonl").read_text()
    assert SELF_CORRECTION.search(calls)  # the recorded slips still match


def test_conversation_stats_counts_clarify_and_self_corrections() -> None:
    from evals.conversation_stats import stats

    turns = [
        {"idx": 0, "counselor": "What's your GPA?", "next_topic": "academics"},
        {"idx": 1, "counselor": REAL_SLIPS[1], "next_topic": "clarify"},
        {"idx": 2, "counselor": NOT_SLIPS[0], "next_topic": "money"},
        {"idx": 3, "counselor": "The counselor couldn't reply. Please retry.", "next_topic": None},
    ]
    s = stats([{"persona": "jose-nm", "source": "voice", "ready_turn": 7, "turns": turns}])
    assert s["clarify_turns"] == 1 and s["clarify_sessions"] == ["jose-nm"]
    assert s["academics_sessions"] == 1 and s["ready"] == 1
    assert s["replies"] == 3  # the error message isn't a reply
    assert [(p, i) for p, i, _ in s["self_corrections"]] == [("jose-nm", 1)]
