from __future__ import annotations

import json
from pathlib import Path

import anthropic
import httpx2
import pytest
from pydantic import BaseModel

from app.core.llm import (
    LLMClient,
    LLMOutputError,
    LLMRateLimitError,
    LLMRefusalError,
    LLMRequestError,
    LLMUnavailableError,
    ReplayMissError,
    request_key,
    use_stage,
    wire_schema,
    with_history_breakpoint,
)
from app.core.logging import Stage
from tests.counselor_fixtures import ScriptedAnthropic, ScriptedParse, ScriptedStream, usage

SONNET = "claude-sonnet-5-5"
OPUS = "claude-opus-5-5"
SYSTEM = "You are a test system prompt."
MSGS = [{"role": "user", "content": "hello"}]


class Pet(BaseModel):
    name: str
    legs: int


SCHEMA = {
    "type": "object",
    "properties": {"ids": {"type": "array", "items": {"type": "integer", "enum": [1, 2]}}},
    "required": ["ids"],
    "additionalProperties": False,
}


def _req() -> httpx2.Request:
    return httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


async def _drain(client: LLMClient, **kw: object) -> tuple[list[str], object]:
    stream = client.stream_text(SONNET, SYSTEM, MSGS, effort="low", max_tokens=256, **kw)  # type: ignore[arg-type]
    return [c async for c in stream], stream


async def test_stream_record_then_replay_roundtrip(tmp_path: Path) -> None:
    fake = ScriptedAnthropic()
    fake.add_stream(ScriptedStream(chunks=["Hel", "lo ", "there"], usage=usage(10, 3, 100, 20)))
    rec = LLMClient(mode="record", cassette_dir=tmp_path, anthropic_client=fake)
    st = Stage("reply")
    chunks, stream = await _drain(rec, stage=st)
    assert chunks == ["Hel", "lo ", "there"]
    assert stream.text == "Hello there"  # type: ignore[attr-defined]
    assert stream.ttft_ms is not None  # type: ignore[attr-defined]
    files = list(tmp_path.glob("stream-*.json"))
    assert len(files) == 1
    cas = json.loads(files[0].read_text())
    assert cas["response"]["chunks"] == ["Hel", "lo ", "there"]
    assert cas["request"]["params"] == {"effort": "low", "max_tokens": 256}
    assert st.input_tokens == 10 and st.output_tokens == 3 and st.cache_read_tokens == 100
    assert st.cache_creation_tokens == 20

    # replay: no transport at all, same chunks and usage
    rep = LLMClient(mode="replay", cassette_dir=tmp_path)
    st2 = Stage("reply")
    chunks2, stream2 = await _drain(rep, stage=st2)
    assert chunks2 == chunks
    assert stream2.usage.output_tokens == 3  # type: ignore[attr-defined]
    assert st2.cost_usd == pytest.approx(st.cost_usd)


async def test_stream_api_params_cache_effort_no_prefill(tmp_path: Path) -> None:
    fake = ScriptedAnthropic()
    fake.add_stream(ScriptedStream(chunks=["ok"]))
    client = LLMClient(mode="live", cassette_dir=tmp_path, anthropic_client=fake)
    await _drain(client)
    kind, kw = fake.calls[0]
    assert kind == "stream"
    assert kw["model"] == SONNET and kw["max_tokens"] == 256
    assert kw["system"] == [
        {"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}
    ]
    assert kw["output_config"] == {"effort": "low"}
    assert "thinking" not in kw and "tool_choice" not in kw and "temperature" not in kw
    assert kw["messages"][-1]["role"] != "assistant"  # no prefill
    assert not list(tmp_path.glob("*.json"))  # live mode doesn't write cassettes


CACHE = {"cache_control": {"type": "ephemeral"}}
REPLY_MSGS = [
    {"role": "user", "content": "hi"},
    {"role": "assistant", "content": "hello"},
    {"role": "user", "content": "I like math"},
    {"role": "system", "content": "note"},
]


async def test_stream_caches_history_on_the_wire_not_in_the_cassette(tmp_path: Path) -> None:
    fake = ScriptedAnthropic()
    fake.add_stream(ScriptedStream(chunks=["ok"]))
    rec = LLMClient(mode="record", cassette_dir=tmp_path, anthropic_client=fake)
    stream = rec.stream_text(
        SONNET, SYSTEM, REPLY_MSGS, effort="low", max_tokens=9, cache_history=True
    )
    _ = [c async for c in stream]
    sent = fake.calls[0][1]["messages"]
    assert sent[2]["content"] == [{"type": "text", "text": "I like math", **CACHE}]
    assert sent[0]["content"] == "hi" and sent[3]["content"] == "note"  # one breakpoint only
    assert REPLY_MSGS[2]["content"] == "I like math"  # caller's list untouched
    plain = {"model": SONNET, "system": SYSTEM, "messages": REPLY_MSGS, "schema": None,
             "params": {"effort": "low", "max_tokens": 9}}  # fmt: skip
    cas_file = next(tmp_path.glob("stream-*.json"))
    assert cas_file.name == f"stream-{request_key('stream', plain)}.json"  # key ignores marker
    assert json.loads(cas_file.read_text())["request"]["messages"] == REPLY_MSGS


async def test_stream_does_not_cache_history_by_default(tmp_path: Path) -> None:
    fake = ScriptedAnthropic()
    fake.add_stream(ScriptedStream(chunks=["ok"]))
    client = LLMClient(mode="live", cassette_dir=tmp_path, anthropic_client=fake)
    stream = client.stream_text(SONNET, SYSTEM, REPLY_MSGS, effort="low", max_tokens=9)
    _ = [c async for c in stream]
    assert fake.calls[0][1]["messages"] == REPLY_MSGS


def test_history_breakpoint_edge_cases() -> None:
    assert with_history_breakpoint([]) == []
    only_system = [{"role": "system", "content": "note"}]
    assert with_history_breakpoint(only_system) == only_system
    a, b = {"type": "text", "text": "a"}, {"type": "text", "text": "b"}
    blocks = [{"role": "user", "content": [a, b]}]
    out = with_history_breakpoint(blocks)
    assert out[0]["content"] == [a, {**b, **CACHE}]
    assert "cache_control" not in blocks[0]["content"][1]  # input untouched


async def test_parse_pydantic_record_replay(tmp_path: Path) -> None:
    fake = ScriptedAnthropic()
    fake.add_parse("Pet", ScriptedParse(output=Pet(name="Rex", legs=4)))
    rec = LLMClient(mode="record", cassette_dir=tmp_path, anthropic_client=fake)
    pet = await rec.parse(SONNET, SYSTEM, MSGS, Pet, effort="medium", max_tokens=1000)
    assert pet == Pet(name="Rex", legs=4)
    kind, kw = fake.calls[0]
    assert kind == "stream"  # structured output is streamed; no SDK eager parsing
    assert "output_format" not in kw
    assert kw["output_config"] == {
        "effort": "medium",
        "format": {"type": "json_schema", "schema": wire_schema(Pet)},
    }
    rep = LLMClient(mode="replay", cassette_dir=tmp_path)
    assert await rep.parse(SONNET, SYSTEM, MSGS, Pet, effort="medium", max_tokens=1000) == pet


async def test_parse_json_schema_uses_output_config_format(tmp_path: Path) -> None:
    fake = ScriptedAnthropic()
    fake.add_parse("json_schema", ScriptedParse(output={"ids": [2]}))
    rec = LLMClient(mode="record", cassette_dir=tmp_path, anthropic_client=fake)
    out = await rec.parse(OPUS, SYSTEM, MSGS, SCHEMA, effort="high")
    assert out == {"ids": [2]}
    _, kw = fake.calls[0]
    assert kw["output_config"] == {
        "effort": "high",
        "format": {"type": "json_schema", "schema": wire_schema(SCHEMA)},
    }
    assert "output_format" not in kw
    rep = LLMClient(mode="replay", cassette_dir=tmp_path)
    assert await rep.parse(OPUS, SYSTEM, MSGS, SCHEMA, effort="high") == {"ids": [2]}


async def test_replay_miss_names_hash(tmp_path: Path) -> None:
    rep = LLMClient(mode="replay", cassette_dir=tmp_path)
    req = {
        "model": SONNET,
        "system": SYSTEM,
        "messages": MSGS,
        "schema": wire_schema(Pet),
        "params": {"effort": "low", "max_tokens": 16000},
    }
    key = request_key("parse", req)
    with pytest.raises(ReplayMissError) as ei:
        await rep.parse(SONNET, SYSTEM, MSGS, Pet, effort="low")
    assert ei.value.key == key and key in str(ei.value)
    with pytest.raises(ReplayMissError):
        await _drain(rep)


def test_request_key_is_stable_and_sensitive() -> None:
    base = {"model": SONNET, "system": SYSTEM, "messages": MSGS, "schema": None, "params": {}}
    assert request_key("stream", base) == request_key("stream", dict(reversed(base.items())))
    assert request_key("stream", base) != request_key("parse", base)
    assert request_key("stream", base) != request_key("stream", {**base, "system": "x"})
    assert request_key("stream", base) != request_key("stream", {**base, "model": OPUS})


async def test_replay_mode_never_builds_api_client(tmp_path: Path) -> None:
    rep = LLMClient(mode="replay", cassette_dir=tmp_path)
    with pytest.raises(RuntimeError):
        rep._api()


async def test_refusal_stream_and_parse(tmp_path: Path) -> None:
    fake = ScriptedAnthropic()
    fake.add_stream(
        ScriptedStream(chunks=[], stop_reason="refusal", refusal_category="general_harms")
    )
    fake.add_parse("Pet", ScriptedParse(output="", stop_reason="refusal", refusal_category="cyber"))
    rec = LLMClient(mode="record", cassette_dir=tmp_path, anthropic_client=fake)
    with pytest.raises(LLMRefusalError) as ei:
        await _drain(rec)
    assert ei.value.category == "general_harms"
    with pytest.raises(LLMRefusalError):
        await rec.parse(SONNET, SYSTEM, MSGS, Pet, effort="low")
    # refusals replay as refusals
    rep = LLMClient(mode="replay", cassette_dir=tmp_path)
    with pytest.raises(LLMRefusalError):
        await _drain(rep)
    with pytest.raises(LLMRefusalError):
        await rep.parse(SONNET, SYSTEM, MSGS, Pet, effort="low")


async def test_truncated_or_invalid_structured_output(tmp_path: Path) -> None:
    fake = ScriptedAnthropic()
    fake.add_parse("Pet", ScriptedParse(output='{"name": "Re', stop_reason="max_tokens"))
    fake.add_parse("Pet", ScriptedParse(output='{"name": "Rex"}'))
    client = LLMClient(mode="live", cassette_dir=tmp_path, anthropic_client=fake)
    with pytest.raises(LLMOutputError, match="max_tokens"):
        await client.parse(SONNET, SYSTEM, MSGS, Pet, effort="low")
    with pytest.raises(LLMOutputError):
        await client.parse(SONNET, SYSTEM, MSGS, Pet, effort="low")


@pytest.mark.parametrize(
    ("exc", "expected", "retryable"),
    [
        (
            anthropic.RateLimitError(
                "slow down", response=httpx2.Response(429, request=_req()), body=None
            ),
            LLMRateLimitError,
            True,
        ),
        (
            anthropic.InternalServerError(
                "oops", response=httpx2.Response(500, request=_req()), body=None
            ),
            LLMUnavailableError,
            True,
        ),
        (
            anthropic.BadRequestError(
                "bad", response=httpx2.Response(400, request=_req()), body=None
            ),
            LLMRequestError,
            False,
        ),
        (anthropic.APIConnectionError(request=_req()), LLMUnavailableError, True),
        (anthropic.APITimeoutError(request=_req()), LLMUnavailableError, True),
    ],
)
async def test_sdk_errors_are_translated(
    tmp_path: Path, exc: Exception, expected: type[Exception], retryable: bool
) -> None:
    fake = ScriptedAnthropic()
    fake.add_parse("Pet", exc)
    fake.add_stream(exc)
    client = LLMClient(mode="live", cassette_dir=tmp_path, anthropic_client=fake)
    with pytest.raises(expected) as ei:
        await client.parse(SONNET, SYSTEM, MSGS, Pet, effort="low")
    assert ei.value.retryable is retryable  # type: ignore[attr-defined]
    with pytest.raises(expected):
        await _drain(client)


USAGE_LIMIT_MSG = (
    "You have reached your specified API usage limits. "
    "You will regain access on 2026-12-01 at 00:00 UTC."
)


@pytest.mark.parametrize(
    "exc",
    [
        anthropic.BadRequestError(
            USAGE_LIMIT_MSG, response=httpx2.Response(400, request=_req()), body=None
        ),
        anthropic.BadRequestError(
            "Your credit balance is too low to access the Anthropic API.",
            response=httpx2.Response(400, request=_req()),
            body=None,
        ),
        anthropic.AuthenticationError(
            "invalid x-api-key", response=httpx2.Response(401, request=_req()), body=None
        ),
        anthropic.PermissionDeniedError(
            "no access", response=httpx2.Response(403, request=_req()), body=None
        ),
    ],
    ids=["usage_limit", "credit_balance", "401", "403"],
)
async def test_account_errors_are_distinct_and_not_retryable(
    tmp_path: Path, exc: Exception, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.core.llm import LLMAccountError

    fake = ScriptedAnthropic()
    fake.add_parse("Pet", exc)
    fake.add_stream(exc)
    client = LLMClient(mode="live", cassette_dir=tmp_path, anthropic_client=fake)
    with pytest.raises(LLMAccountError) as ei:
        await client.parse(SONNET, SYSTEM, MSGS, Pet, effort="low")
    assert ei.value.retryable is False and isinstance(ei.value, LLMRequestError)
    with pytest.raises(LLMAccountError):
        await _drain(client)
    logged = capsys.readouterr()
    assert "llm_account_error" in logged.out + logged.err
    assert exc.message in logged.out + logged.err  # type: ignore[attr-defined]


def test_plain_bad_request_is_not_an_account_error() -> None:
    from app.core.llm import is_account_error

    assert not is_account_error(400, "messages: field required")
    assert not is_account_error(404, "model not found")
    assert is_account_error(400, USAGE_LIMIT_MSG)


async def test_usage_cost_includes_cache_write_and_binds_via_contextvar(tmp_path: Path) -> None:
    fake = ScriptedAnthropic()
    fake.add_parse(
        "Pet", ScriptedParse(output=Pet(name="a", legs=1), usage=usage(1000, 100, 10_000, 2000))
    )
    client = LLMClient(mode="live", cassette_dir=tmp_path, anthropic_client=fake)
    st = Stage("extract")
    with use_stage(st):
        await client.parse(SONNET, SYSTEM, MSGS, Pet, effort="low")
    # sonnet: $2 in, $10 out, $0.10 cache read, $2.50 cache write
    expected = (1000 * 2 + 100 * 10 + 10_000 * 0.10 + 2000 * 2.50) / 1_000_000
    assert st.cost_usd == pytest.approx(expected)
    assert st.model == SONNET
    assert st.cache_read_tokens == 10_000 and st.cache_creation_tokens == 2000


async def test_invalid_output_records_usage_and_cassette_then_raises(tmp_path: Path) -> None:
    """Schema-invalid JSON must not escape as pydantic.ValidationError (SDK eager parse)."""
    fake = ScriptedAnthropic()
    fake.add_parse("Pet", ScriptedParse(output='{"name": "Rex", "legs": "many"}'))
    rec = LLMClient(mode="record", cassette_dir=tmp_path, anthropic_client=fake)
    st = Stage("extract")
    with pytest.raises(LLMOutputError, match="validation"):
        await rec.parse(SONNET, SYSTEM, MSGS, Pet, effort="low", stage=st)
    assert st.input_tokens == 1200  # usage recorded before validation
    assert len(list(tmp_path.glob("parse-*.json"))) == 1  # cassette written
    rep = LLMClient(mode="replay", cassette_dir=tmp_path)
    with pytest.raises(LLMOutputError):
        await rep.parse(SONNET, SYSTEM, MSGS, Pet, effort="low")


async def test_fake_transport_validates_eagerly_like_the_sdk() -> None:
    from pydantic import ValidationError

    fake = ScriptedAnthropic()
    fake.add_parse("Pet", ScriptedParse(output='{"name": 1}'))
    with pytest.raises(ValidationError):
        await fake.messages.parse(model=SONNET, max_tokens=1, messages=MSGS, output_format=Pet)


async def test_replayed_refusal_yields_partial_chunks_then_raises(tmp_path: Path) -> None:
    fake = ScriptedAnthropic()
    fake.add_stream(ScriptedStream(chunks=["Sure, ", "so"], stop_reason="refusal"))
    rec = LLMClient(mode="record", cassette_dir=tmp_path, anthropic_client=fake)
    for client in (rec, LLMClient(mode="replay", cassette_dir=tmp_path)):
        got: list[str] = []
        with pytest.raises(LLMRefusalError):
            async for c in client.stream_text(SONNET, SYSTEM, MSGS, effort="low", max_tokens=9):
                got.append(c)
        assert got == ["Sure, ", "so"]


def test_cassette_writes_are_atomic(tmp_path: Path) -> None:
    from app.core.llm import CassetteStore

    store = CassetteStore(tmp_path / "nested")
    p = store.save("parse", "abc", {"model": "m"}, {"text": "{}"})
    assert json.loads(p.read_text())["key"] == "abc"
    assert [f.name for f in (tmp_path / "nested").iterdir()] == ["parse-abc.json"]


def test_cassette_dir_comes_from_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import get_settings
    from app.core.llm import DEFAULT_CASSETTE_DIR

    monkeypatch.setattr(get_settings(), "LLM_CASSETTE_DIR", tmp_path)
    assert LLMClient.from_settings().cassette_dir == tmp_path
    monkeypatch.setattr(get_settings(), "LLM_CASSETTE_DIR", None)
    assert LLMClient.from_settings().cassette_dir == DEFAULT_CASSETTE_DIR


def test_structured_output_schemas_stay_under_complexity_limits() -> None:
    """Walk the SDK-transformed schemas actually sent for the extractor and recommender."""
    from app.core.llm import MAX_OPTIONAL_PARAMS, MAX_UNION_PARAMS, schema_complexity
    from app.counselor.extractor import ExtractionWire
    from app.counselor.recommender import build_output_schema
    from app.schemas import ExtractionResult
    from tests.counselor_fixtures import FakeRetriever, scenario_profile

    cands = FakeRetriever(limit=40).candidates(scenario_profile(), 40)
    cands[0] = cands[0].model_copy(update={"cip4": None})  # exercise the no-major sentinel
    for schema in (wire_schema(ExtractionWire), wire_schema(build_output_schema(cands))):
        c = schema_complexity(schema)
        assert c.optional <= MAX_OPTIONAL_PARAMS and c.unions <= MAX_UNION_PARAMS, c
        assert c.optional == 0 and c.unions == 0
    # the counter does catch the original (rejected) design
    bad = schema_complexity(wire_schema(ExtractionResult))
    assert bad.unions > MAX_UNION_PARAMS
