"""Voice reply latency experiments: which model and settings get the first words out sooner.

The voice pipeline waits on the counselor reply twice: for the first text token, and
then for the first speakable sentence (``SentenceChunker``), which is what text-to-speech
starts on. This harness times both, plus the full reply, for several reply setups ("arms")
on the same real conversation turns, in one run.

Inputs: the recorded reply requests from the live run (``evals/recordings/stream-*.json``,
exact history + per-turn counselor note as the app sent them). The system prompt is
rebuilt as the app's current *voice* prompt (``reply_system_prompt("voice")``), so every
arm answers a spoken turn.

Method (latency guide rules: compare within one run, same inputs, same client):
* conversations are replayed turn by turn, in order, so a history cache can carry over;
* every turn goes to every arm back to back, sequentially, in an order rotated per turn,
  so service drift over the run hits every arm alike;
* nothing runs concurrently.

Subcommands::

    run     --conversations 6 --max-turns 10 [--arms a,b] [--out DIR]   (billed)
    report  --run DIR                                                    (free)
    judge   --run DIR [--turns 30]                                       (billed, Opus)

``run`` writes ``<out>/calls.jsonl`` (one row per arm x turn: timings, usage, cost, reply
text). ``report`` prints a markdown table: first text / first sentence / full reply
(p50, p90), cache reads, cost per turn, and voice-style checks. ``judge`` asks Opus 5.5,
blind and in random order, whether each arm's reply is as good as today's for the same
turn, and writes ``<out>/judge.jsonl``.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [p for p in (str(_REPO), str(_REPO / "backend")) if p not in sys.path]

import argparse  # noqa: E402
import asyncio  # noqa: E402
import glob  # noqa: E402
import json  # noqa: E402
import random  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
from collections import defaultdict  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from typing import Any  # noqa: E402

RECORDINGS = _REPO / "evals" / "recordings"
RUNS = _REPO / "evals" / "voice_latency"  # committed run data (small: ~300 KB a run)
SEED = 20261129


@dataclass(frozen=True)
class Arm:
    name: str
    model: str
    effort: str = "low"
    thinking: dict[str, Any] | None = None  # None = model default (adaptive)
    cache_history: bool = False
    note: str = ""


ARMS: dict[str, Arm] = {
    a.name: a
    for a in (
        Arm("sonnet", "claude-sonnet-5-5", note="today: Sonnet 5.5, low effort, adaptive thinking"),
        Arm(
            "sonnet-nothink",
            "claude-sonnet-5-5",
            thinking={"type": "between_tools"},
            note="thinking off (between_tools)",
        ),
        Arm(
            "sonnet-cache",
            "claude-sonnet-5-5",
            cache_history=True,
            note="also cache the history (breakpoint on the newest user message)",
        ),
        Arm("haiku", "claude-haiku-5-5", note="Haiku 5.5, low effort, adaptive thinking"),
        Arm(
            "haiku-nothink",
            "claude-haiku-5-5",
            thinking={"type": "disabled"},
            note="Haiku 5.5, thinking off",
        ),
    )
}
BASELINE = "sonnet"


# ------------------------------------------------------------------ inputs


def load_conversations(min_turns: int = 8) -> list[list[dict[str, Any]]]:
    """Recorded reply requests grouped by conversation, each sorted by turn."""
    conv: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in sorted(glob.glob(str(RECORDINGS / "stream-*.json"))):
        req = json.loads(Path(f).read_text())["request"]
        conv[req["messages"][0]["content"]].append(req)
    out = []
    for reqs in conv.values():
        reqs.sort(key=lambda r: len(r["messages"]))
        # one request per turn (a re-recorded turn would repeat a length)
        seen: dict[int, dict[str, Any]] = {}
        for r in reqs:
            seen.setdefault(len(r["messages"]), r)
        turns = [seen[k] for k in sorted(seen)]
        if len(turns) >= min_turns:
            out.append(turns)
    out.sort(key=lambda t: t[0]["messages"][0]["content"])
    return out


def pick(conversations: list[list[dict[str, Any]]], n: int, max_turns: int) -> list[list[dict]]:
    rng = random.Random(SEED)
    chosen = rng.sample(conversations, min(n, len(conversations)))
    return [c[:max_turns] for c in chosen]


def with_history_breakpoint(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copy of ``messages`` with a cache breakpoint on the newest user message.

    The last message is the per-turn counselor note (changes every turn), so the
    breakpoint goes on the user message before it: the next turn's request repeats
    that prefix exactly and reads it from cache.
    """
    msgs = [dict(m) for m in messages]
    for i in range(len(msgs) - 1, -1, -1):
        if msgs[i]["role"] == "user":
            text = msgs[i]["content"]
            msgs[i]["content"] = [
                {"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}
            ]
            break
    return msgs


# ------------------------------------------------------------------ timing one call


@dataclass
class Timing:
    first_token_ms: float | None = None  # first content of any kind (thinking included)
    first_text_ms: float | None = None  # first visible text
    first_sentence_ms: float | None = None  # first chunk the TTS would start on
    total_ms: float | None = None
    text: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    stop_reason: str | None = None
    error: str | None = None


async def time_call(client: Any, arm: Arm, system: str, messages: list[dict]) -> Timing:
    from app.core.llm import LLMClient
    from app.voice.chunker import SentenceChunker

    t = Timing()
    chunker = SentenceChunker()
    kwargs: dict[str, Any] = {
        "model": arm.model,
        "max_tokens": 4096,
        "system": LLMClient.system_blocks(system),
        "messages": with_history_breakpoint(messages) if arm.cache_history else messages,
        "output_config": {"effort": arm.effort},
    }
    if arm.thinking is not None:
        kwargs["thinking"] = arm.thinking
    t0 = time.perf_counter()
    ms = lambda: round((time.perf_counter() - t0) * 1000, 1)  # noqa: E731
    try:
        async with client.messages.stream(**kwargs) as s:
            async for ev in s:
                if ev.type == "content_block_start" and t.first_token_ms is None:
                    t.first_token_ms = ms()
                elif ev.type == "content_block_delta" and ev.delta.type == "text_delta":
                    if t.first_text_ms is None:
                        t.first_text_ms = ms()
                    t.text += ev.delta.text
                    if t.first_sentence_ms is None and chunker.push(ev.delta.text):
                        t.first_sentence_ms = ms()
            final = await s.get_final_message()
        t.total_ms = ms()
        if t.first_sentence_ms is None and t.text.strip():
            t.first_sentence_ms = t.total_ms  # one short sentence: TTS starts at the end
        u = final.usage
        t.usage = {
            "input_tokens": u.input_tokens,
            "output_tokens": u.output_tokens,
            "cache_read_tokens": u.cache_read_input_tokens or 0,
            "cache_creation_tokens": u.cache_creation_input_tokens or 0,
        }
        t.stop_reason = final.stop_reason
    except Exception as exc:  # recorded, not fatal: one failed call shouldn't sink the run
        t.error = f"{type(exc).__name__}: {exc}"[:300]
    return t


# ------------------------------------------------------------------ run


def _client() -> Any:
    import anthropic

    from app.core.config import get_settings

    key = get_settings().ANTHROPIC_API_KEY
    if key is None:
        raise SystemExit("ANTHROPIC_API_KEY is not set (backend/.env)")
    return anthropic.AsyncAnthropic(api_key=key.get_secret_value())


async def run(args: argparse.Namespace) -> None:
    from app.core.cost import cost_usd
    from app.counselor.orchestrator import reply_system_prompt

    arms = [ARMS[a] for a in args.arms.split(",")]
    convs = pick(load_conversations(), args.conversations, args.max_turns)
    system = reply_system_prompt("voice")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    calls = out / "calls.jsonl"
    if calls.exists():
        raise SystemExit(f"{calls} exists; pick a new --out")
    meta = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "arms": [a.__dict__ for a in arms],
        "conversations": len(convs),
        "turns": sum(len(c) for c in convs),
        "seed": SEED,
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    client = _client()
    n_total = meta["turns"] * len(arms)
    done = 0
    spent = 0.0
    with calls.open("a") as f:
        for ci, conv in enumerate(convs):
            for ti, req in enumerate(conv):
                k = (ci * 7 + ti) % len(arms)
                order = arms[k:] + arms[:k]
                for arm in order:
                    t = await time_call(client, arm, system, req["messages"])
                    cost = cost_usd(arm.model, **t.usage) if t.usage else 0.0
                    spent += cost
                    row = {
                        "conv": ci,
                        "turn": ti,
                        "arm": arm.name,
                        "model": arm.model,
                        "user": req["messages"][-2]["content"] if len(req["messages"]) >= 2 else "",
                        **{k2: v for k2, v in t.__dict__.items() if k2 != "usage"},
                        **t.usage,
                        "cost_usd": round(cost, 6),
                    }
                    f.write(json.dumps(row) + "\n")
                    f.flush()
                    done += 1
                    status = t.error or f"text {t.first_text_ms} ms, sentence {t.first_sentence_ms}"
                    print(f"[{done}/{n_total}] c{ci} t{ti} {arm.name:15} {status}  ${spent:.3f}")
                    if spent > args.max_usd:
                        raise SystemExit(f"stopped: spend ${spent:.2f} > --max-usd {args.max_usd}")
    meta["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    meta["cost_usd"] = round(spent, 4)
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    print(f"wrote {calls}  (${spent:.3f})")


# ------------------------------------------------------------------ report


_SYMBOLS = re.compile(r"[$%&*#\[\]()/•]|\d|^\s*[-*]\s", re.M)


def style(text: str) -> dict[str, Any]:
    """Voice prompt rules that can be checked mechanically.

    The digit check is crude: it also flags names that read fine aloud ("4-H").
    """
    words = len(text.split())
    return {
        "words": words,
        "over_40": words > 40,
        "questions": text.count("?"),
        "symbols": bool(_SYMBOLS.search(text)),
    }


def pct(vals: list[float], p: float) -> float | None:
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return None
    i = (len(vals) - 1) * p
    lo, hi = int(i), min(int(i) + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (i - lo)


def load_calls(run_dir: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (run_dir / "calls.jsonl").read_text().splitlines()]


def paired_delta(rows: list[dict], arm: str, metric: str) -> tuple[float | None, int, int]:
    """Median per-turn difference vs the baseline (arm - baseline), and how many of the
    paired turns the arm was faster on."""
    by: dict[tuple[int, int], dict[str, float]] = defaultdict(dict)
    for r in rows:
        if r.get(metric) is not None and not r.get("error"):
            by[(r["conv"], r["turn"])][r["arm"]] = r[metric]
    diffs = [v[arm] - v[BASELINE] for v in by.values() if arm in v and BASELINE in v]
    faster = sum(d < 0 for d in diffs)
    return pct(diffs, 0.5), faster, len(diffs)


def fmt(v: float | None, unit: str = "") -> str:
    if v is None:
        return "—"
    return f"{v / 1000:.2f} s" if unit == "s" else f"{v:.0f}"


def render_report(rows: list[dict[str, Any]], judge: list[dict[str, Any]] | None = None) -> str:
    arms = list(dict.fromkeys(r["arm"] for r in rows))
    lines = [
        "| Setup | First words p50 / p90 | First sentence p50 / p90 | Full reply p50 | "
        "Sentence vs today (median, faster on) | Cache read / uncached input (mean tokens) | "
        "Output tokens (mean) | Cost per turn | Errors |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for arm in arms:
        rs = [r for r in rows if r["arm"] == arm]
        ok = [r for r in rs if not r.get("error")]
        ft = [r["first_text_ms"] for r in ok]
        fs = [r["first_sentence_ms"] for r in ok]
        tot = [r["total_ms"] for r in ok]

        def mean(k: str, ok: list[dict[str, Any]] = ok) -> float:
            return sum(r.get(k, 0) for r in ok) / max(len(ok), 1)

        if arm == BASELINE:
            delta = "—"
        else:
            d, faster, n = paired_delta(rows, arm, "first_sentence_ms")
            delta = "—" if d is None else f"{d / 1000:+.2f} s, {faster}/{n}"
        lines.append(
            f"| {arm} | {fmt(pct(ft, 0.5), 's')} / {fmt(pct(ft, 0.9), 's')} | "
            f"{fmt(pct(fs, 0.5), 's')} / {fmt(pct(fs, 0.9), 's')} | {fmt(pct(tot, 0.5), 's')} | "
            f"{delta} | {mean('cache_read_tokens'):.0f} / {mean('input_tokens'):.0f} | "
            f"{mean('output_tokens'):.0f} | ${mean('cost_usd'):.4f} | {len(rs) - len(ok)} |"
        )
    lines += [
        "",
        "Voice style (mechanical checks on the voice prompt's rules):",
        "",
        "| Setup | Words p50 / p90 | Over 40 words | Not exactly one question "
        "| Digits or symbols |",
        "|---|---|---|---|---|",
    ]
    for arm in arms:
        ok = [r for r in rows if r["arm"] == arm and not r.get("error")]
        st = [style(r["text"]) for r in ok]
        n = max(len(st), 1)
        lines.append(
            f"| {arm} | {fmt(pct([s['words'] for s in st], 0.5))} / "
            f"{fmt(pct([s['words'] for s in st], 0.9))} | "
            f"{sum(s['over_40'] for s in st) / n:.0%} | "
            f"{sum(s['questions'] != 1 for s in st) / n:.0%} | "
            f"{sum(s['symbols'] for s in st) / n:.0%} |"
        )
    if judge:
        lines += [
            "",
            "Blind judge (Opus 5.5) vs today's reply on the same turn:",
            "",
            "| Setup | Better | Same | Worse | n |",
            "|---|---|---|---|---|",
        ]
        for arm in arms:
            js = [j for j in judge if j["arm"] == arm and j.get("verdict")]
            if not js:
                continue
            c = {v: sum(j["verdict"] == v for j in js) for v in ("better", "same", "worse")}
            lines.append(f"| {arm} | {c['better']} | {c['same']} | {c['worse']} | {len(js)} |")
    return "\n".join(lines)


def report(args: argparse.Namespace) -> None:
    run_dir = Path(args.run)
    judge_path = run_dir / "judge.jsonl"
    judge = (
        [json.loads(x) for x in judge_path.read_text().splitlines()]
        if judge_path.exists()
        else None
    )
    print(render_report(load_calls(run_dir), judge))


# ------------------------------------------------------------------ judge

JUDGE_SYSTEM = """You compare two replies a college counselor could say out loud to a high \
school student in a voice conversation. The student hears the reply through a speaker.

A good reply: responds to what the student actually said, is accurate, warm and natural \
when spoken, follows the private counselor note's suggested next topic, asks at most one \
question (last), stays short (about 40 words at most), and contains nothing that sounds \
wrong read aloud (lists, symbols, digits, abbreviations).

Judge only quality, not which is shorter for its own sake. Answer with JSON: \
{"winner": "A" | "B" | "tie", "reason": "<one sentence>"}."""

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "winner": {"type": "string", "enum": ["A", "B", "tie"]},
        "reason": {"type": "string"},
    },
    "required": ["winner", "reason"],
    "additionalProperties": False,
}


def _context(req_messages: list[dict[str, Any]]) -> str:
    parts = []
    for m in req_messages[-7:]:
        role = {"user": "Student", "assistant": "Counselor", "system": "Private counselor note"}
        content = m["content"] if isinstance(m["content"], str) else m["content"][0]["text"]
        parts.append(f"{role[m['role']]}: {content}")
    return "\n\n".join(parts)


def _add_judge_cost(run_dir: Path, meta: dict[str, Any], spent: float) -> None:
    meta["judge_cost_usd"] = round(meta.get("judge_cost_usd", 0.0) + spent, 4)
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2))


async def judge(args: argparse.Namespace) -> None:
    from app.core.cost import cost_usd

    run_dir = Path(args.run)
    rows = [r for r in load_calls(run_dir) if not r.get("error")]
    meta = json.loads((run_dir / "meta.json").read_text())
    convs = pick(load_conversations(), meta["conversations"], 10_000)
    by: dict[tuple[int, int], dict[str, dict]] = defaultdict(dict)
    for r in rows:
        by[(r["conv"], r["turn"])][r["arm"]] = r
    keys = sorted(k for k, v in by.items() if BASELINE in v)
    rng = random.Random(SEED)
    keys = sorted(rng.sample(keys, min(args.turns, len(keys))))
    out = run_dir / "judge.jsonl"
    done = (
        {(j["conv"], j["turn"], j["arm"]) for j in map(json.loads, out.read_text().splitlines())}
        if out.exists()
        else set()
    )
    client = _client()
    spent = 0.0
    with out.open("a") as f:
        for conv, turn in keys:
            ctx = _context(convs[conv][turn]["messages"])
            for arm, r in by[(conv, turn)].items():
                if arm == BASELINE or (conv, turn, arm) in done:
                    continue
                base = by[(conv, turn)][BASELINE]
                flip = rng.random() < 0.5
                a, b = (r, base) if flip else (base, r)
                user = (
                    f"Conversation so far (latest last):\n\n{ctx}\n\n"
                    f"Reply A:\n{a['text']}\n\nReply B:\n{b['text']}"
                )
                async with client.messages.stream(
                    model="claude-opus-5-5",
                    max_tokens=2000,
                    system=JUDGE_SYSTEM,
                    messages=[{"role": "user", "content": user}],
                    output_config={
                        "effort": "low",
                        "format": {"type": "json_schema", "schema": JUDGE_SCHEMA},
                    },
                ) as s:
                    msg = await s.get_final_message()
                u = msg.usage
                spent += cost_usd(
                    "claude-opus-5-5",
                    u.input_tokens,
                    u.output_tokens,
                    u.cache_read_input_tokens or 0,
                    u.cache_creation_input_tokens or 0,
                )
                text = next((blk.text for blk in msg.content if blk.type == "text"), "{}")
                try:
                    w = json.loads(text)
                except ValueError:
                    w = {"winner": None, "reason": text[:200]}
                arm_letter = "A" if flip else "B"
                verdict = (
                    None
                    if w.get("winner") is None
                    else "same"
                    if w["winner"] == "tie"
                    else "better"
                    if w["winner"] == arm_letter
                    else "worse"
                )
                rec = {"conv": conv, "turn": turn, "arm": arm, "verdict": verdict,
                       "arm_shown_as": arm_letter, "winner": w.get("winner"),
                       "reason": w.get("reason")}  # fmt: skip
                f.write(json.dumps(rec) + "\n")
                f.flush()
                print(f"c{conv} t{turn} {arm:15} {verdict}  ${spent:.3f}")
                if spent > args.max_usd:
                    _add_judge_cost(run_dir, meta, spent)
                    raise SystemExit(f"stopped: spend ${spent:.2f} > --max-usd {args.max_usd}")
    _add_judge_cost(run_dir, meta, spent)
    print(f"wrote {out}  (${spent:.3f})")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--conversations", type=int, default=6)
    r.add_argument("--max-turns", type=int, default=10)
    r.add_argument("--arms", default=",".join(ARMS))
    r.add_argument("--out", default=str(RUNS / "voice-latency-2"))
    r.add_argument("--max-usd", type=float, default=3.0)
    rp = sub.add_parser("report")
    rp.add_argument("--run", default=str(RUNS / "voice-latency-1"))
    j = sub.add_parser("judge")
    j.add_argument("--run", default=str(RUNS / "voice-latency-1"))
    j.add_argument("--turns", type=int, default=30)
    j.add_argument("--max-usd", type=float, default=3.0)
    args = ap.parse_args()
    if args.cmd == "run":
        asyncio.run(run(args))
    elif args.cmd == "report":
        report(args)
    else:
        asyncio.run(judge(args))


if __name__ == "__main__":
    main()
