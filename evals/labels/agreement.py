"""Second-rater check on the retrieval labels: a human and other model families re-score
a fixed sample of the judged schools blind, and we report how often they agree with the
Opus judge that produced ``labels.yaml``.

What is compared is the **S1 soft-fit score** (0 poor / 1 acceptable / 2 strong) for
schools that already passed the hard criteria H1-H4 (criteria.md). Those rows are the
only judgment calls in the benchmark; hard criteria are computed from data.

Subcommands (run from ``backend/``)::

    uv run python ../evals/labels/agreement.py sample            # (re)build sample.yaml
    uv run python ../evals/labels/agreement.py human --rater allen
    uv run python ../evals/labels/agreement.py judge --rater qwen2.5-7b \\
        --model qwen2.5:7b-instruct --base-url http://localhost:11434/v1
    uv run python ../evals/labels/agreement.py judge --rater gpt --model <openai model> \\
        --base-url https://api.openai.com/v1 --api-key-env OPENAI_API_KEY
    uv run python ../evals/labels/agreement.py report

* ``sample``: up to ``--per-persona`` (12) rows per labeled persona, seeded, so every
  rater sees the same rows. The human sees them in a shuffled order with no Opus score.
* ``human``: one key per school (same display as ``label.py``): 0 / 1 / 2, ``s`` unsure
  (excluded from agreement, counted), ``b`` back, ``q`` quit. Saved after every key.
* ``judge``: any OpenAI-compatible chat endpoint (OpenAI, Ollama's ``/v1``, LM Studio,
  a friend's server). One call per school with the persona card, the school row and the
  frozen S1 rubric from criteria.md; the model answers ``{"s1": 0|1|2, "why": "..."}``.
  ``--all`` judges every shown row instead of the sample. Resumable.
* ``report``: pairwise table over all raters (Opus included): rows in common, exact
  0/1/2 agreement, acceptable (S1 >= 1) agreement and Cohen's kappa on acceptable.
  Writes ``docs/label_agreement.md``.

Rater files live in ``evals/labels/agreement/<rater>.json``.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [p for p in (str(_REPO), str(_REPO / "backend")) if p not in sys.path]

import argparse  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
from collections.abc import Callable, Iterator  # noqa: E402
from datetime import date  # noqa: E402
from itertools import combinations  # noqa: E402
from typing import Any  # noqa: E402

import yaml  # noqa: E402

from evals.common import (  # noqa: E402
    DEFAULT_LABELS,
    LABELS_DIR,
    PERSONA_DIR,
    Persona,
    load_persona,
)
from evals.labels.label import load_labels_doc, read_key, render_header, render_row  # noqa: E402
from evals.labels.pool import POOLS_DIR  # noqa: E402

AGREE_DIR = LABELS_DIR / "agreement"
SAMPLE_PATH = AGREE_DIR / "sample.yaml"
FINDINGS_PATH = AGREE_DIR / "FINDINGS.md"  # hand-written analysis, appended to the report
RATIONALES_DIR = LABELS_DIR / "rationales"
CRITERIA = LABELS_DIR / "criteria.md"
REPORT_PATH = _REPO / "docs" / "label_agreement.md"
REFERENCE = "opus"
SEED = 20261128
_ANSI = re.compile(r"\033\[[0-9;]*m")

Row = dict[str, str]


# ------------------------------------------------------------------ data


def labeled_personas(labels_path: Path = DEFAULT_LABELS) -> list[str]:
    return sorted(k for k in load_labels_doc(labels_path) if not str(k).startswith("_"))


def shown_rows(persona_id: str, pools_dir: Path = POOLS_DIR) -> list[Row]:
    """Every row the Opus judge scored: the pool plus any dated top-up."""
    import csv

    rows: list[Row] = []
    for name in (f"{persona_id}.csv", f"{persona_id}.extra.csv"):
        path = pools_dir / name
        if path.exists():
            with open(path, newline="", encoding="utf-8") as f:
                rows += list(csv.DictReader(f))
    seen: set[str] = set()
    out = []
    for r in rows:
        if r["unitid"] not in seen:
            seen.add(r["unitid"])
            out.append(r)
    return out


def opus_scores(rationales_dir: Path = RATIONALES_DIR) -> dict[str, dict[int, int]]:
    """Reference scores from the Opus judge's rationale files (main + top-up)."""
    out: dict[str, dict[int, int]] = {}
    for path in sorted(rationales_dir.glob("*.jsonl")):
        pid = path.name.split(".")[0]
        for line in path.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                out.setdefault(pid, {})[int(rec["unitid"])] = int(rec["s1"])
    return out


def build_sample(
    personas: list[str], per_persona: int, seed: int = SEED, pools_dir: Path = POOLS_DIR
) -> dict[str, list[int]]:
    sample: dict[str, list[int]] = {}
    for pid in personas:
        ids = [int(r["unitid"]) for r in shown_rows(pid, pools_dir)]
        rng = random.Random(f"{seed}:{pid}")
        sample[pid] = sorted(rng.sample(ids, min(per_persona, len(ids))))
    return sample


def load_sample(path: Path = SAMPLE_PATH) -> dict[str, list[int]]:
    if not path.exists():
        raise SystemExit(f"no sample at {path}: run `agreement.py sample` first")
    doc = yaml.safe_load(path.read_text()) or {}
    return {k: [int(u) for u in v] for k, v in (doc.get("personas") or {}).items()}


def rater_path(rater: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", rater) or rater == REFERENCE:
        raise SystemExit(f"bad rater name {rater!r} (letters, digits, . _ -; not {REFERENCE!r})")
    return AGREE_DIR / f"{rater}.json"


def load_rater(path: Path) -> dict[str, Any]:
    if path.exists():
        return dict(json.loads(path.read_text()))
    return {"scores": {}}


def save_rater(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")


def flat_scores(doc: dict[str, Any]) -> dict[tuple[str, int], int]:
    """(persona, unitid) -> 0/1/2; 'unsure' and missing are dropped."""
    out: dict[tuple[str, int], int] = {}
    for pid, rows in (doc.get("scores") or {}).items():
        for uid, rec in rows.items():
            s = rec.get("s1") if isinstance(rec, dict) else rec
            if s in (0, 1, 2):
                out[(pid, int(uid))] = int(s)
    return out


# ------------------------------------------------------------------ display


def student_card(persona: Persona) -> str:
    """label.py's header plus the stats and constraints the Opus labeler's rationales use
    (undermatch, budget, home state for out-of-state publics)."""
    h = persona.hidden

    def v(key: str) -> str:
        val = h.get(key)
        return "-" if val in (None, "", []) else str(val)

    extra = (
        f"  GPA: {v('gpa')} | SAT: {v('sat')} | ACT: {v('act')} | home: {v('home_state')} | "
        f"income: {v('income_bracket')} | budget cap: {v('budget_cap')} | "
        f"max distance: {v('max_distance_miles')} mi"
    )
    return render_header(persona) + "\n" + extra


HUMAN_KEYS = "  [0] poor  [1] acceptable  [2] strong   [s] unsure (left out)  [b]ack  [q]uit+save"


def school_text(row: Row, i: int, n: int, prev: Any) -> str:
    """label.py's row without its key footer (its 'unsure = 0' doesn't apply here)."""
    return "\n".join(render_row(row, i, n, prev).splitlines()[:-1])


# ------------------------------------------------------------------ human


def label_human(
    rater: str,
    sample: dict[str, list[int]],
    keys: Iterator[str] | None = None,
    out: Callable[[str], None] = print,
    path: Path | None = None,
    pools_dir: Path = POOLS_DIR,
) -> str:
    """Blind loop over the sample. Returns 'done' or 'quit'."""
    path = path or rater_path(rater)
    doc = load_rater(path)
    if doc.get("scores") and doc.get("kind") not in (None, "human"):
        raise SystemExit(f"{path.name} holds model scores; use a different --rater name")
    doc.update(rater=rater, kind="human")
    scores: dict[str, dict[str, Any]] = doc.setdefault("scores", {})
    queue: list[tuple[Persona, Row]] = []
    for pid, ids in sample.items():
        persona = load_persona(PERSONA_DIR / f"{pid}.yaml")
        by_id = {int(r["unitid"]): r for r in shown_rows(pid, pools_dir)}
        rows = [by_id[u] for u in ids if u in by_id]
        random.Random(f"{SEED}:order:{pid}").shuffle(rows)
        queue += [(persona, r) for r in rows]
    next_key: Callable[[], str] = (lambda: next(keys, "q")) if keys is not None else read_key

    def score_of(i: int) -> Any:
        p, r = queue[i]
        return (scores.get(p.id) or {}).get(r["unitid"], {}).get("s1")

    i = next((k for k in range(len(queue)) if score_of(k) is None), len(queue))
    out(f"{len(queue)} schools in the sample; {i} already scored. Read the S1 cheat sheet first.")
    last_persona = ""
    while i < len(queue):
        persona, row = queue[i]
        if persona.id != last_persona:
            out("\n" + student_card(persona))
            last_persona = persona.id
        out(school_text(row, i, len(queue), score_of(i)) + "\n" + HUMAN_KEYS)
        key = next_key()
        if key == "q":
            save_rater(path, doc)
            out(f"saved ({sum(len(v) for v in scores.values())}/{len(queue)}) -> {path}")
            return "quit"
        if key == "b":
            i = max(0, i - 1)
            last_persona = ""
            continue
        if key in ("0", "1", "2", "s"):
            val: int | str = int(key) if key != "s" else "unsure"
            scores.setdefault(persona.id, {})[row["unitid"]] = {"s1": val}
            save_rater(path, doc)
            i += 1
    doc["finished_at"] = date.today().isoformat()
    save_rater(path, doc)
    out(f"done: {len(queue)} schools -> {path}")
    return "done"


# ------------------------------------------------------------------ model judge


def rubric_text(criteria: Path = CRITERIA) -> str:
    text = criteria.read_text()
    start = text.index("### Soft criterion S1")
    end = text.index("## Procedure")
    return text[start:end].strip()


def judge_messages(persona: Persona, row: Row, rubric: str) -> list[dict[str, str]]:
    card = _ANSI.sub("", student_card(persona))
    school = "\n".join(_ANSI.sub("", school_text(row, 0, 1, None)).splitlines()[2:])
    system = (
        "You are labeling a college-recommendation benchmark. Every school you see already "
        "passes the hard criteria (major offered, net price within budget, distance or "
        "region, admission plausibility). Score only soft fit, S1, with this frozen rubric:\n\n"
        f"{rubric}\n\n"
        "Scorecard net price for a public school is the in-state figure; for a public "
        "outside the student's home state use the out-of-state estimate when shown.\n\n"
        'Answer with JSON only: {"s1": 0 or 1 or 2, "why": "<one short sentence>"}'
    )
    user = f"Student:\n{card}\n\nSchool (net price is at the student's income bracket):\n{school}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def parse_s1(text: str) -> tuple[int, str]:
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            obj = json.loads(m.group(0))
            s = obj["s1"]
            if type(s) is int and s in (0, 1, 2):
                return s, str(obj.get("why", ""))[:300]
        except (ValueError, KeyError, TypeError):
            pass
    m2 = re.search(r'"?s1"?\s*[:=]\s*([012])(?![\d.])', text)
    if m2:
        return int(m2.group(1)), ""
    raise ValueError(f"no S1 score in model output: {text[:200]!r}")


def chat(
    base_url: str,
    model: str,
    messages: list[dict[str, str]],
    api_key: str = "",
    temperature: float | None = 0.0,
    timeout_s: float = 180.0,
    transport: Any = None,
) -> str:
    import httpx

    body: dict[str, Any] = {"model": model, "messages": messages}
    if temperature is not None:
        body["temperature"] = temperature
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    with httpx.Client(timeout=timeout_s, transport=transport) as client:
        r = client.post(f"{base_url.rstrip('/')}/chat/completions", json=body, headers=headers)
        if r.status_code == 400 and "temperature" in r.text and "temperature" in body:
            body.pop("temperature")  # some reasoning models only accept the default
            r = client.post(f"{base_url.rstrip('/')}/chat/completions", json=body, headers=headers)
        r.raise_for_status()
        return str(r.json()["choices"][0]["message"]["content"] or "")


def resolve_api_key(env_name: str) -> str:
    if not env_name:
        return ""
    if os.environ.get(env_name):
        return os.environ[env_name]
    try:  # backend/.env, read by the script at run time (never printed)
        from dotenv import dotenv_values

        val = dotenv_values(_REPO / "backend" / ".env").get(env_name)
        if val:
            return str(val)
    except ImportError:
        pass
    raise SystemExit(f"{env_name} is not set (environment or backend/.env)")


def judge(
    rater: str,
    model: str,
    base_url: str,
    targets: dict[str, list[int]],
    api_key: str = "",
    temperature: float | None = 0.0,
    out: Callable[[str], None] = print,
    path: Path | None = None,
    send: Callable[[list[dict[str, str]]], str] | None = None,
    pools_dir: Path = POOLS_DIR,
) -> int:
    """Score every target row not yet scored. Returns the number of failures."""
    path = path or rater_path(rater)
    doc = load_rater(path)
    if doc.get("scores") and (doc.get("model"), doc.get("base_url")) != (model, base_url):
        raise SystemExit(
            f"{path.name} already holds scores from {doc.get('model')} at {doc.get('base_url')}; "
            "use a different --rater name"
        )
    doc.update(rater=rater, kind="model", model=model, base_url=base_url)
    scores: dict[str, dict[str, Any]] = doc.setdefault("scores", {})
    rubric = rubric_text()
    call = send or (lambda msgs: chat(base_url, model, msgs, api_key, temperature))
    total = sum(len(v) for v in targets.values())
    done = failures = scored = 0
    t0 = time.perf_counter()
    for pid, ids in targets.items():
        persona = load_persona(PERSONA_DIR / f"{pid}.yaml")
        by_id = {int(r["unitid"]): r for r in shown_rows(pid, pools_dir)}
        for uid in ids:
            done += 1
            if str(uid) in (scores.get(pid) or {}) or uid not in by_id:
                continue
            row = by_id[uid]
            try:
                text = call(judge_messages(persona, row, rubric))
                s1, why = parse_s1(text)
            except Exception as e:  # noqa: BLE001 - keep going; a rerun retries failures
                failures += 1
                out(f"  [{done}/{total}] {pid} {row['name']}: FAILED ({str(e)[:120]})")
                continue
            scores.setdefault(pid, {})[str(uid)] = {"s1": s1, "why": why}
            scored += 1
            save_rater(path, doc)
            out(f"  [{done}/{total}] {pid} {row['name']}: {s1}  {why[:90]}")
    if failures == 0:
        doc["finished_at"] = date.today().isoformat()
    save_rater(path, doc)
    have = sum(1 for p, ids in targets.items() for u in ids if str(u) in (scores.get(p) or {}))
    out(
        f"{rater}: {scored} new, {have}/{total} scored, {failures} failed "
        f"in {time.perf_counter() - t0:.0f}s -> {path}"
    )
    return failures


# ------------------------------------------------------------------ report


def cohen_kappa(a: list[int], b: list[int]) -> float | None:
    """Kappa for two binary raters; None when undefined (both constant and equal)."""
    n = len(a)
    if n == 0:
        return None
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    if pe >= 1:
        return None
    return (po - pe) / (1 - pe)


def pair_stats(x: dict[tuple[str, int], int], y: dict[tuple[str, int], int]) -> dict[str, Any]:
    common = sorted(set(x) & set(y))
    a = [x[k] for k in common]
    b = [y[k] for k in common]
    acc_a = [int(s >= 1) for s in a]
    acc_b = [int(s >= 1) for s in b]
    n = len(common)
    return {
        "n": n,
        "exact": sum(p == q for p, q in zip(a, b, strict=True)) / n if n else None,
        "acceptable": sum(p == q for p, q in zip(acc_a, acc_b, strict=True)) / n if n else None,
        "kappa": cohen_kappa(acc_a, acc_b),
        "rate_x": sum(acc_a) / n if n else None,
        "rate_y": sum(acc_b) / n if n else None,
    }


def all_raters(agree_dir: Path = AGREE_DIR) -> dict[str, dict[str, Any]]:
    raters: dict[str, dict[str, Any]] = {
        REFERENCE: {
            "kind": "model",
            "model": "claude-opus-5-5 (original labeler)",
            "flat": {(p, u): s for p, d in opus_scores().items() for u, s in d.items()},
        }
    }
    for path in sorted(agree_dir.glob("*.json")):
        doc = json.loads(path.read_text())
        unsure = sum(
            1
            for rows in (doc.get("scores") or {}).values()
            for rec in rows.values()
            if isinstance(rec, dict) and rec.get("s1") == "unsure"
        )
        raters[path.stem] = {
            "kind": doc.get("kind", "?"),
            "model": doc.get("model", "human"),
            "flat": flat_scores(doc),
            "unsure": unsure,
        }
    return raters


def _pct(v: float | None) -> str:
    return "-" if v is None else f"{v:.0%}"


def _k(v: float | None) -> str:
    return "-" if v is None else f"{v:.2f}"


def render_report(
    raters: dict[str, dict[str, Any]],
    sample: dict[str, list[int]],
    findings: Path | None = None,
) -> str:
    in_sample = {(p, u) for p, ids in sample.items() for u in ids}
    lines = [
        "# Label agreement (second raters vs the Opus labeler)",
        "",
        "Generated by `evals/labels/agreement.py report`. Each rater scored S1 soft fit "
        "(0 poor / 1 acceptable / 2 strong, criteria.md) blind, on schools that already pass "
        "the hard criteria. Second raters see a student card with GPA/tests, home state and "
        "budget plus the school row; the Opus labeler's rationales show it used the same facts. "
        "*Acceptable* = S1 >= 1, before `labels.yaml`'s 10-25 cap. Cohen's "
        "kappa corrects acceptable agreement for chance.",
        "",
        "The Opus reference is the original labeler's per-school scores "
        "(`evals/labels/rationales/`). Top-up rows were scored by a second Opus instance that "
        "had seen the first one's rationales and could tell the rows were system picks "
        "(criteria.md changelog).",
        "",
        f"Sample: {len(in_sample)} schools across {len(sample)} labeled students "
        f"(seeded, up to {max((len(v) for v in sample.values()), default=0)} per student; "
        "students with fewer judged schools contribute fewer rows: "
        + ", ".join(f"{p} {len(v)}" for p, v in sorted(sample.items()) if len(v) < 12)
        + ").",
        "",
        "## Raters",
        "",
        "| Rater | Kind | Model | Sample rows scored | Unsure (excluded) |",
        "|---|---|---|---|---|",
    ]
    for name, r in raters.items():
        n_s = len(set(r["flat"]) & in_sample)
        lines.append(f"| {name} | {r['kind']} | {r['model']} | {n_s} | {r.get('unsure', 0)} |")
    lines += [
        "",
        "## Pairwise agreement on the sample",
        "",
        "| Pair | Rows | Exact 0/1/2 | Acceptable agree | Cohen's kappa "
        "| Acceptable rate (A / B) |",
        "|---|---|---|---|---|---|",
    ]
    for (na, ra), (nb, rb) in combinations(raters.items(), 2):
        xa = {k: v for k, v in ra["flat"].items() if k in in_sample}
        xb = {k: v for k, v in rb["flat"].items() if k in in_sample}
        st = pair_stats(xa, xb)
        if st["n"]:
            lines.append(
                f"| {na} vs {nb} | {st['n']} | {_pct(st['exact'])} | {_pct(st['acceptable'])} | "
                f"{_k(st['kappa'])} | {_pct(st['rate_x'])} / {_pct(st['rate_y'])} |"
            )
    full = [
        (name, pair_stats(raters[REFERENCE]["flat"], r["flat"]))
        for name, r in raters.items()
        if name != REFERENCE and len(set(r["flat"]) - in_sample) > 0
    ]
    if full:
        lines += [
            "",
            "## Every judged row (raters that scored beyond the sample)",
            "",
            "| Pair | Rows | Exact 0/1/2 | Acceptable agree | Cohen's kappa |",
            "|---|---|---|---|---|",
        ]
        for name, st in full:
            lines.append(
                f"| {REFERENCE} vs {name} | {st['n']} | {_pct(st['exact'])} | "
                f"{_pct(st['acceptable'])} | {_k(st['kappa'])} |"
            )
    lines += [
        "",
        "Reading kappa: below 0.2 slight, 0.2-0.4 fair, 0.4-0.6 moderate, 0.6-0.8 "
        "substantial, above 0.8 near-perfect (Landis & Koch). Small samples make these "
        "numbers noisy; the row counts are shown for that reason.",
        "",
    ]
    if findings is not None and findings.exists():
        lines += [findings.read_text().rstrip(), ""]
    return "\n".join(lines)


# ------------------------------------------------------------------ cli


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--per-persona", type=int, default=12)
    s.add_argument("--force", action="store_true", help="overwrite an existing sample")
    h = sub.add_parser("human")
    h.add_argument("--rater", required=True)
    j = sub.add_parser("judge")
    j.add_argument("--rater", required=True)
    j.add_argument("--model", required=True)
    j.add_argument("--base-url", default="http://localhost:11434/v1")
    j.add_argument("--api-key-env", default="", help="env var holding the key, e.g. OPENAI_API_KEY")
    j.add_argument("--temperature", default="0", help="number, or 'none' to omit")
    j.add_argument("--all", action="store_true", help="judge every shown row, not just the sample")
    sub.add_parser("report")
    a = ap.parse_args(argv)

    if a.cmd == "sample":
        if SAMPLE_PATH.exists() and not a.force:
            print(f"{SAMPLE_PATH} exists (raters may have used it); --force to rebuild")
            return 1
        sample = build_sample(labeled_personas(), a.per_persona)
        SAMPLE_PATH.parent.mkdir(parents=True, exist_ok=True)
        SAMPLE_PATH.write_text(
            yaml.safe_dump(
                {"seed": SEED, "per_persona": a.per_persona, "personas": sample},
                sort_keys=True,
                default_flow_style=None,
                width=100,
            )
        )
        n_rows = sum(len(v) for v in sample.values())
        print(f"{n_rows} rows, {len(sample)} students -> {SAMPLE_PATH}")
        return 0
    if a.cmd == "human":
        label_human(a.rater, load_sample())
        return 0
    if a.cmd == "judge":
        if a.all:
            targets = {p: [int(r["unitid"]) for r in shown_rows(p)] for p in labeled_personas()}
        else:
            targets = load_sample()
        temp = None if a.temperature.lower() == "none" else float(a.temperature)
        fails = judge(a.rater, a.model, a.base_url, targets, resolve_api_key(a.api_key_env), temp)
        return 1 if fails else 0
    if a.cmd == "report":
        text = render_report(all_raters(), load_sample(), FINDINGS_PATH)
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(text)
        print(text)
        print(f"-> {REPORT_PATH}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
