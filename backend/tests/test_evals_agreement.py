"""Second-rater agreement tool: sample, blind human loop, model judge parsing, kappa, report."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.labels import agreement as ag  # noqa: E402


def test_kappa_known_values() -> None:
    assert ag.cohen_kappa([1, 1, 0, 0], [1, 1, 0, 0]) == pytest.approx(1.0)
    assert ag.cohen_kappa([1, 0, 1, 0], [0, 1, 0, 1]) == pytest.approx(-1.0)
    # po = 0.75, pa = pb = 0.5 -> pe = 0.5 -> kappa 0.5
    assert ag.cohen_kappa([1, 1, 0, 0], [1, 0, 0, 0]) == pytest.approx(0.5)
    assert ag.cohen_kappa([1, 1], [1, 1]) is None  # undefined, not a fake 1.0
    assert ag.cohen_kappa([], []) is None


def test_pair_stats_uses_common_rows_and_acceptable_cut() -> None:
    x = {("a", 1): 2, ("a", 2): 0, ("a", 3): 1}
    y = {("a", 1): 1, ("a", 2): 0, ("b", 9): 2}
    st = ag.pair_stats(x, y)
    assert st["n"] == 2
    assert st["exact"] == pytest.approx(0.5)  # 2 vs 1 differs, 0 vs 0 same
    assert st["acceptable"] == pytest.approx(1.0)  # both acceptable, both not


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ('{"s1": 2, "why": "direct path"}', 2),
        ('Sure!\n```json\n{"s1": 0, "why": "x"}\n```', 0),
        ("s1: 1 because adjacent", 1),
    ],
)
def test_parse_s1(text: str, want: int) -> None:
    assert ag.parse_s1(text)[0] == want


def test_parse_s1_rejects_garbage() -> None:
    with pytest.raises(ValueError):
        ag.parse_s1('{"s1": 5}')


def test_sample_is_deterministic_and_bounded() -> None:
    personas = ag.labeled_personas()
    a = ag.build_sample(personas, 12)
    b = ag.build_sample(personas, 12)
    assert a == b
    opus = ag.opus_scores()
    for pid, ids in a.items():
        assert 1 <= len(ids) <= 12
        assert set(ids) <= set(opus[pid]), f"{pid}: sampled a row Opus never scored"


def test_committed_sample_matches_builder() -> None:
    saved = ag.load_sample()
    assert saved == ag.build_sample(ag.labeled_personas(), 12)


def test_human_loop_blind_resume_unsure_and_back(tmp_path: Path) -> None:
    pid = ag.labeled_personas()[0]
    sample = {pid: ag.load_sample()[pid][:3]}
    path = tmp_path / "r.json"
    shown: list[str] = []
    # score, unsure, quit
    assert ag.label_human("r", sample, iter(["2", "s", "q"]), shown.append, path) == "quit"
    doc = json.loads(path.read_text())
    vals = sorted(str(v["s1"]) for v in doc["scores"][pid].values())
    assert vals == ["2", "unsure"]
    assert not any("opus" in line.lower() for line in shown)  # no reference score shown
    # resume: back over the unsure row, change it to 1, then finish
    assert ag.label_human("r", sample, iter(["b", "1", "0"]), shown.append, path) == "done"
    flat = ag.flat_scores(json.loads(path.read_text()))
    assert sorted(flat.values()) == [0, 1, 2]


def test_judge_scores_and_resumes(tmp_path: Path) -> None:
    pid = ag.labeled_personas()[0]
    targets = {pid: ag.load_sample()[pid][:2]}
    path = tmp_path / "m.json"
    calls: list[list[dict[str, str]]] = []

    def send(msgs: list[dict[str, str]]) -> str:
        calls.append(msgs)
        return '{"s1": 1, "why": "ok"}'

    fails = ag.judge("m", "fake", "http://x", targets, out=lambda s: None, path=path, send=send)
    assert fails == 0 and len(calls) == 2
    assert "Soft criterion S1" in calls[0][0]["content"]  # frozen rubric is in the prompt
    assert "\033[" not in calls[0][1]["content"]  # no terminal colour codes
    ag.judge("m", "fake", "http://x", targets, out=lambda s: None, path=path, send=send)
    assert len(calls) == 2  # already scored -> no new calls


def test_judge_counts_failures_without_saving_them(tmp_path: Path) -> None:
    pid = ag.labeled_personas()[0]
    targets = {pid: ag.load_sample()[pid][:1]}
    path = tmp_path / "m.json"
    fails = ag.judge(
        "m", "fake", "http://x", targets, out=lambda s: None, path=path, send=lambda m: "nope"
    )
    assert fails == 1
    assert ag.flat_scores(json.loads(path.read_text())) == {}


def test_report_includes_pairs(tmp_path: Path) -> None:
    sample = ag.load_sample()
    opus = ag.opus_scores()
    flat = {(p, u): opus[p][u] for p, ids in sample.items() for u in ids}
    raters = {
        ag.REFERENCE: {"kind": "model", "model": "opus", "flat": flat},
        "copy": {"kind": "human", "model": "human", "flat": dict(flat), "unsure": 0},
    }
    text = ag.render_report(raters, sample)
    assert "| opus vs copy |" in text and "| 1.00 |" in text


def test_rater_name_validation() -> None:
    with pytest.raises(SystemExit):
        ag.rater_path("opus")
    with pytest.raises(SystemExit):
        ag.rater_path("../x")


@pytest.mark.parametrize("bad", ['{"s1": 1.5}', '{"s1": true}', '{"s1": "2"}'])
def test_parse_s1_only_exact_ints(bad: str) -> None:
    with pytest.raises(ValueError):
        ag.parse_s1(bad)


def test_card_shows_stats_and_human_footer_says_unsure_is_left_out(tmp_path: Path) -> None:
    pid = "aaliyah-ga"
    shown: list[str] = []
    ag.label_human(
        "r", {pid: ag.load_sample()[pid][:1]}, iter(["q"]), shown.append, tmp_path / "r.json"
    )
    text = "\n".join(shown)
    assert "SAT: 1480" in text and "home: GA" in text and "budget cap: 5000" in text
    assert "unsure (left out)" in text and "unsure(=0)" not in text


def test_judge_prompt_has_stats() -> None:
    from evals.common import PERSONA_DIR, load_persona

    persona = load_persona(PERSONA_DIR / "aaliyah-ga.yaml")
    row = ag.shown_rows("aaliyah-ga")[0]
    user = ag.judge_messages(persona, row, "rubric")[1]["content"]
    assert "SAT: 1480" in user and row["name"] in user and "[0] poor" not in user


def test_judge_refuses_mixing_models(tmp_path: Path) -> None:
    pid = ag.labeled_personas()[0]
    targets = {pid: ag.load_sample()[pid][:1]}
    path = tmp_path / "m.json"
    ok = '{"s1": 1, "why": "ok"}'
    ag.judge("m", "a", "http://x", targets, out=lambda s: None, path=path, send=lambda m: ok)
    with pytest.raises(SystemExit):
        ag.judge("m", "b", "http://x", targets, out=lambda s: None, path=path, send=lambda m: ok)
