"""Recall regression gate: re-run retrieval for the labeled students on a committed slice of
the database and fail if recall@10 drops below the recorded baseline.

Why a slice: CI has no Scorecard data or embedding model. Every school the current
retriever puts in a labeled student's full-database top 10 is in that student's
``judged_unitids`` (criteria.md, pooling), so the union of judged schools (537) is a small
universe that approximates the full database for these students. It is a proxy, not a
replica: earnings percentiles are computed within the candidate set, Stage A only considers
majors offered by some school in the database, and pool size affects band balancing. On
the slice, mean recall@10 matches the full database to within 0.01, but 10 of 12 students'
top-10 lists differ somewhat (``full_db_reference.json`` keeps the full-DB lists; ``check``
prints the overlap). The query vectors for the 24 profiles (12 gold + 12 end-to-end) are
recorded once with the real embedder, so CI needs no model download and no API key.

What it catches: changes to filters, pricing, admission estimates, Stage A mapping or
profile handling that drop or reorder acceptable schools among the judged ones (breaking
Stage A takes recall from 0.60 to 0.34). What it can't catch: rerank-weight changes (on
the full database they mostly pull in never-judged schools, which this universe doesn't
contain; see docs/failure_analysis.md item 4), any change that brings in schools outside
the judged set, or problems in the full dataset itself.

Run from ``backend/``::

    # 1. once, and whenever labels or the query text change (needs the full DB + model)
    DATABASE_URL=<full db> uv run python ../evals/recall_gate.py export \\
        --from-run ../evals/results/live-full-1
    # 2. CI and local checks (any *_test database; it is truncated and reloaded)
    DATABASE_URL=<..._test db> uv run python ../evals/recall_gate.py check [--update-baseline]

Files (``evals/bench/``): ``institutions.jsonl`` / ``programs.jsonl.gz`` (the slice),
``e2e_profiles.json`` (each student's extracted profile from the live run),
``query_vectors.json`` (recorded embeddings), ``baseline.json`` (recall to defend).
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [p for p in (str(_REPO), str(_REPO / "backend")) if p not in sys.path]

import argparse  # noqa: E402
import asyncio  # noqa: E402
import dataclasses  # noqa: E402
import gzip  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
from datetime import date  # noqa: E402
from typing import Any  # noqa: E402

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from app.retrieval.major_match import BACHELORS  # noqa: E402
from app.retrieval.metrics import recall_at_k  # noqa: E402
from app.retrieval.retriever import Retriever  # noqa: E402
from app.schemas import RetrievalMode, StudentProfile  # noqa: E402
from evals.ablation import Label, default_embedder, load_labels  # noqa: E402
from evals.common import DEFAULT_LABELS, PERSONA_DIR, gold_profile, load_persona  # noqa: E402
from evals.retrieval_eval import topk  # noqa: E402

BENCH_DIR = _REPO / "evals" / "bench"
INST_PATH = BENCH_DIR / "institutions.jsonl"
PROG_PATH = BENCH_DIR / "programs.jsonl.gz"
E2E_PATH = BENCH_DIR / "e2e_profiles.json"
VECTORS_PATH = BENCH_DIR / "query_vectors.json"
BASELINE_PATH = BENCH_DIR / "baseline.json"
CIP_EMBEDDINGS = _REPO / "data" / "fixtures" / "cip_embeddings.jsonl"
MODE: RetrievalMode = "hybrid_rerank"
K = 10
TOLERANCE = 0.02  # mean recall@10 may wobble this much before the gate fails


# ------------------------------------------------------------------ embedders


def _key(text_: str) -> str:
    return hashlib.sha256(text_.encode()).hexdigest()[:24]


class RecordingEmbedder:
    """Wraps the real embedder and remembers every query vector (rounded)."""

    def __init__(self, inner: Any):
        self.inner = inner
        self.vectors: dict[str, dict[str, Any]] = {}

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = [[round(float(x), 6) for x in v] for v in self.inner.embed(texts)]
        for t, v in zip(texts, out, strict=True):
            self.vectors[_key(t)] = {"text": t, "vector": v}
        return out


class MissingVectorError(RuntimeError):
    pass


class ReplayEmbedder:
    """Serves recorded vectors; an unseen query text means the query building changed."""

    def __init__(self, vectors: dict[str, dict[str, Any]]):
        self.vectors = vectors

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            rec = self.vectors.get(_key(t))
            if rec is None:
                raise MissingVectorError(
                    f"no recorded vector for query text {t[:80]!r}. The Stage A query text "
                    "changed; re-run `recall_gate.py export` against the full database."
                )
            out.append(rec["vector"])
        return out


# ------------------------------------------------------------------ core


def labeled(labels_path: Path = DEFAULT_LABELS) -> dict[str, Label]:
    return {p: lab for p, lab in load_labels(labels_path).items() if lab.acceptable}


async def run_top10(
    sm: async_sessionmaker[AsyncSession],
    embedder: Any,
    labels: dict[str, Label],
    e2e: dict[str, Any],
) -> dict[str, dict[str, list[int]]]:
    retriever = Retriever(embedder=embedder)
    out: dict[str, dict[str, list[int]]] = {}
    async with sm() as session:
        for pid in sorted(labels):
            hidden = load_persona(PERSONA_DIR / f"{pid}.yaml").hidden
            gold, _ = await topk(session, retriever, gold_profile(hidden), (MODE,), K)
            entry = {"gold": gold[MODE]}
            if pid in e2e:
                prof = StudentProfile.model_validate(e2e[pid])
                got, _ = await topk(session, retriever, prof, (MODE,), K)
                entry["e2e"] = got[MODE]
            out[pid] = entry
    return out


def score(top: dict[str, dict[str, list[int]]], labels: dict[str, Label]) -> dict[str, Any]:
    per: dict[str, dict[str, float]] = {}
    for pid, entry in top.items():
        per[pid] = {
            kind: round(recall_at_k(ranked, labels[pid].acceptable, K), 4)
            for kind, ranked in entry.items()
        }
    means = {}
    for kind in ("gold", "e2e"):
        vals = [v[kind] for v in per.values() if kind in v]
        means[kind] = round(sum(vals) / len(vals), 4) if vals else None
    return {"mode": MODE, "k": K, "recall": means, "per_persona": per}


def compare(current: dict[str, Any], baseline: dict[str, Any], tol: float = TOLERANCE) -> list[str]:
    """Failure messages (empty = pass)."""
    fails = []
    for kind in ("gold", "e2e"):
        cur, base = current["recall"].get(kind), baseline["recall"].get(kind)
        if base is None:
            continue
        if cur is None or cur < base - tol:
            fails.append(f"recall@{K} {kind}: {cur} < baseline {base} - {tol}")
    return fails


def _engine(url: str) -> Any:
    return create_async_engine(url, poolclass=NullPool)


# ------------------------------------------------------------------ export (full DB)


async def export(database_url: str, from_run: Path) -> None:
    from app.db.models import CipCode, Institution, Program
    from ingest.scorecard import InstitutionRecord, ProgramRecord

    labels = labeled()
    universe = sorted(set().union(*(lab.judged for lab in labels.values())))
    e2e = {}
    for pid in labels:
        path = from_run / f"{pid}.json"
        if path.exists():
            prof = json.loads(path.read_text()).get("final_profile")
            if prof is not None:
                e2e[pid] = prof

    engine = _engine(database_url)
    sm = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sm() as session:
            inst_fields = [f.name for f in dataclasses.fields(InstitutionRecord)]
            insts = (
                (await session.execute(select(Institution).where(Institution.unitid.in_(universe))))
                .scalars()
                .all()
            )
            prog_rows = (
                await session.execute(
                    select(Program, CipCode.title)
                    .join(CipCode, CipCode.cip4 == Program.cip4)
                    .where(Program.unitid.in_(universe), Program.credential_level == BACHELORS)
                    .order_by(Program.unitid, Program.cip4, Program.credential_level)
                )
            ).all()
        prog_fields = [f.name for f in dataclasses.fields(ProgramRecord)]
        BENCH_DIR.mkdir(parents=True, exist_ok=True)
        with open(INST_PATH, "w") as f:
            for i in sorted(insts, key=lambda x: x.unitid):
                f.write(json.dumps({k: getattr(i, k) for k in inst_fields}) + "\n")
        with gzip.open(PROG_PATH, "wt") as f:
            for p, title in prog_rows:
                rec = {k: getattr(p, k) for k in prog_fields if k != "cip_title"}
                f.write(json.dumps({**rec, "cip_title": title}) + "\n")
        E2E_PATH.write_text(json.dumps(e2e, indent=1, sort_keys=True) + "\n")

        rec_emb = RecordingEmbedder(default_embedder())
        top = await run_top10(sm, rec_emb, labels, e2e)
    finally:
        await engine.dispose()
    VECTORS_PATH.write_text(json.dumps(rec_emb.vectors, sort_keys=True) + "\n")
    full = score(top, labels)
    (BENCH_DIR / "full_db_reference.json").write_text(
        json.dumps({**full, "top10": top, "exported_at": date.today().isoformat()}, indent=1) + "\n"
    )
    print(
        f"exported {len(insts)} schools, {len(prog_rows)} programs, {len(e2e)} e2e profiles, "
        f"{len(rec_emb.vectors)} query vectors. Full-DB recall@{K}: {full['recall']}"
    )


# ------------------------------------------------------------------ check (bench DB)


async def load_bench(database_url: str) -> None:
    from sqlalchemy import make_url

    from ingest.load import _read_jsonl, load_cip_embeddings, load_records
    from ingest.scorecard import InstitutionRecord, ProgramRecord

    if not (make_url(database_url).database or "").endswith("_test"):
        raise SystemExit("refusing to truncate a database whose name doesn't end in _test")

    engine = _engine(database_url)
    sm = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sm() as session, session.begin():
            await session.execute(text("TRUNCATE program, institution RESTART IDENTITY CASCADE"))
            insts = [InstitutionRecord(**d) for d in _read_jsonl(INST_PATH)]
            with gzip.open(PROG_PATH, "rt") as f:
                progs = [ProgramRecord(**json.loads(line)) for line in f if line.strip()]
            await load_records(session, insts, progs)
            await load_cip_embeddings(session, CIP_EMBEDDINGS)
    finally:
        await engine.dispose()


async def check(database_url: str) -> dict[str, Any]:
    from evals.db_setup import ensure_database, migrate

    await ensure_database(database_url)  # refuses anything not ending in _test
    await asyncio.to_thread(migrate)
    await load_bench(database_url)
    labels = labeled()
    e2e = json.loads(E2E_PATH.read_text())
    vectors = json.loads(VECTORS_PATH.read_text())
    engine = _engine(database_url)
    try:
        top = await run_top10(
            async_sessionmaker(engine, expire_on_commit=False), ReplayEmbedder(vectors), labels, e2e
        )
    finally:
        await engine.dispose()
    return {**score(top, labels), "top10": top}


def overlap_with_full(current: dict[str, Any]) -> str:
    ref_path = BENCH_DIR / "full_db_reference.json"
    if not ref_path.exists():
        return ""
    ref = json.loads(ref_path.read_text()).get("top10", {})
    same = total = 0
    for pid, entry in current.get("top10", {}).items():
        for kind, ranked in entry.items():
            full = ref.get(pid, {}).get(kind)
            if full is not None:
                same += len(set(ranked) & set(full))
                total += len(full)
    return f"overlap with full-DB top 10s: {same}/{total} schools" if total else ""


def report(current: dict[str, Any], baseline: dict[str, Any] | None) -> str:
    lines = [f"recall@{K} ({MODE}) on the bench slice: {current['recall']}"]
    ov = overlap_with_full(current)
    if ov:
        lines.append(ov)
    if baseline:
        lines.append(f"baseline ({baseline.get('recorded_at', '?')}): {baseline['recall']}")
        for pid, cur in sorted(current["per_persona"].items()):
            base = baseline["per_persona"].get(pid, {})
            diffs = [
                f"{kind} {base.get(kind)} -> {v}"
                for kind, v in cur.items()
                if base.get(kind) is not None and abs(v - base[kind]) > 1e-9
            ]
            if diffs:
                lines.append(f"  {pid}: " + ", ".join(diffs))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from app.core.config import get_settings

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="build evals/bench/ from the full database")
    e.add_argument("--from-run", type=Path, required=True)
    c = sub.add_parser("check", help="run the gate on a *_test database")
    c.add_argument("--update-baseline", action="store_true")
    a = ap.parse_args(argv)
    url = get_settings().DATABASE_URL

    if a.cmd == "export":
        asyncio.run(export(url, a.from_run))
        return 0
    try:
        current = asyncio.run(check(url))
    except MissingVectorError as err:
        print(f"FAIL stale query vectors: {err}")
        return 1
    baseline = json.loads(BASELINE_PATH.read_text()) if BASELINE_PATH.exists() else None
    print(report(current, baseline))
    if a.update_baseline or baseline is None:
        doc = {k: current[k] for k in ("mode", "k", "recall", "per_persona")}
        doc["recorded_at"] = date.today().isoformat()
        BASELINE_PATH.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
        print(f"baseline written -> {BASELINE_PATH}")
        return 0
    fails = compare(current, baseline)
    for f in fails:
        print(f"FAIL {f}")
    if not fails:
        better = any(
            (current["recall"][k] or 0) > (baseline["recall"][k] or 0) + TOLERANCE
            for k in ("gold", "e2e")
        )
        print("PASS" + (" (recall improved; consider --update-baseline)" if better else ""))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
