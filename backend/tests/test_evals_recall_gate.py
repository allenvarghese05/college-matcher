"""Recall gate: scoring, baseline comparison, recorded-vector embedders, committed bench files."""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals import recall_gate as rg  # noqa: E402
from evals.ablation import Label  # noqa: E402


def _labels() -> dict[str, Label]:
    return {
        "a": Label(acceptable={1, 2, 3, 4}, judged={1, 2, 3, 4, 5, 6}),
        "b": Label(acceptable={9}, judged={9, 10}),
    }


def test_score_means_and_per_persona() -> None:
    top = {"a": {"gold": [1, 2, 5, 6], "e2e": [1, 5]}, "b": {"gold": [9], "e2e": [10]}}
    s = rg.score(top, _labels())
    assert s["per_persona"]["a"] == {"gold": 0.5, "e2e": 0.25}  # denominators min(10, 4)
    assert s["per_persona"]["b"] == {"gold": 1.0, "e2e": 0.0}
    assert s["recall"] == {"gold": 0.75, "e2e": 0.125}


def test_compare_tolerance() -> None:
    base = {"recall": {"gold": 0.60, "e2e": 0.60}}
    assert rg.compare({"recall": {"gold": 0.59, "e2e": 0.61}}, base) == []  # within 0.02
    fails = rg.compare({"recall": {"gold": 0.57, "e2e": 0.60}}, base)
    assert len(fails) == 1 and "gold" in fails[0]
    assert rg.compare({"recall": {"gold": None, "e2e": 0.6}}, base)  # missing = fail


def test_recording_then_replay_round_trip() -> None:
    class Inner:
        def embed(self, texts: list[str]) -> list[list[float]]:
            return [[0.1234567, float(len(t))] for t in texts]

    rec = rg.RecordingEmbedder(Inner())
    assert rec.embed(["hello"]) == [[0.123457, 5.0]]
    rep = rg.ReplayEmbedder(rec.vectors)
    assert rep.embed(["hello"]) == [[0.123457, 5.0]]
    with pytest.raises(rg.MissingVectorError, match="re-run"):
        rep.embed(["changed query"])


def test_bench_files_cover_every_labeled_student() -> None:
    labels = rg.labeled()
    e2e = json.loads(rg.E2E_PATH.read_text())
    baseline = json.loads(rg.BASELINE_PATH.read_text())
    vectors = json.loads(rg.VECTORS_PATH.read_text())
    assert set(baseline["per_persona"]) == set(labels)
    assert set(e2e) == set(labels)
    assert len(vectors) >= len(labels)  # at least one query per student
    insts = {json.loads(line)["unitid"] for line in rg.INST_PATH.read_text().splitlines()}
    assert set().union(*(lab.judged for lab in labels.values())) <= insts
    with gzip.open(rg.PROG_PATH, "rt") as f:
        first = json.loads(f.readline())
    assert first["credential_level"] == 3 and first["cip_title"]


def test_baseline_matches_its_own_per_persona_numbers() -> None:
    b = json.loads(rg.BASELINE_PATH.read_text())
    for kind in ("gold", "e2e"):
        vals = [v[kind] for v in b["per_persona"].values()]
        assert b["recall"][kind] == pytest.approx(sum(vals) / len(vals), abs=1e-4)
