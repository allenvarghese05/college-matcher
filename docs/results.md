# College Matcher v2 — eval results

> **Internal benchmark, not ground truth.** Simulated students (made-up personas), relevance labels judged by an LLM (not a human), and Scorecard data limits. See Caveats.

Run `live-20261130-152135` · mode **record** · transport `anthropic` · simulator `qwen2.5:7b-instruct` · reply/extract `claude-sonnet-5-5` · recommend `claude-opus-5-5` · embedder `BAAI/bge-small-en-v1.5` · git `a39f3bea1e` · 2026-11-30

Personas: **36** (not_ready 3, ok 33)

## Headline

| Metric | Value |
|---|---|
| **Groundedness** (verified claims / all claims) — lead metric | **0.997** (1250/1254) |
| Hallucinated-school rate (recs not in retrieved set) | 0.000 (0/304) |
| Extraction precision / recall (micro, all fields) | 0.851 / 0.676 |
| Extraction precision / recall (micro, `interests` scored as interest signal across fields — see Caveats) | 0.881 / 0.711 |
| Questions-asked coverage (planned via next_topic) | 0.852 (0.745) |
| recall@10 gold / e2e (hybrid_rerank) | 0.602 / 0.521 |
| Sessions reaching recommendations | 33/36 |
| Turns per session (mean / max) | 11.4 / 12 |
| Cost per session (mean) | $0.1799 |
| Simulator guard: multi-leak messages / character breaks / unasked reveals | 2 / 0 / 27 (of 411 messages) |

## What changed since the previous run (`live-full-1`, 2026-11-20)

This run is the current app end to end. It has the fixed retriever live (not re-scored offline), follow-up questions (`counselor_reply.v4`), `recommender.v4` and history caching. Same 36 personas, Ollama simulator, 12-turn cap and settings. One run each, with a stochastic simulator, so read small differences as noise.

| | `live-full-1` | this run |
|---|---|---|
| Sessions reaching recommendations | 36 / 36 | 33 / 36 |
| Follow-up questions per session (mean) | 0 | 2.4 |
| Turn the student became ready (median, 1-based) | 8 | 10 |
| Turns per session (mean) | 10.3 | 11.4 |
| Activities topic asked | 29 / 36 sessions | 13 / 36 sessions |
| Extraction precision / recall | 0.878 / 0.728 | 0.851 / 0.676 |
| Questions-asked coverage | 0.887 | 0.852 |
| recall@10 gold / e2e (hybrid_rerank, final labels) | 0.312 / 0.352 (old retriever, re-scored) | 0.602 / 0.521 |
| Cost per session (all / completed only) | $0.2067 / $0.2067 | $0.1799 / $0.1900 |

- **Follow-ups make readiness later.** Paired by persona, every student became ready on the same turn or later, +0 to +4 turns, median +2. Leaving out the follow-up turns, the median is the same as before, so the follow-ups account for the shift.
- **Three students ran out of the 12-turn cap:**
  - jamal-md had four follow-ups and was never asked about income.
  - maya-oh was asked about income on turn 11 and answered with a budget. The counselor asked again on turn 12 with the ranges, but the run ended before the student could answer.
  - destiny-ms is an extraction miss, not clearly a follow-up effect. The planner did ask about interests, but "being a nurse" went only into `dream_without_money`, and neither `interests` nor `intended_majors` was captured. The previous run had `intended_majors: ["nursing"]`.

  A real student can keep talking past 12 turns, and the "Show my matches" button stays, so this is partly a harness limit. Still, matches arrive later.
- **Follow-ups crowd out the activities question.** The activities topic was asked in 13 of 36 sessions, down from 29. A follow-up answer often names one activity ("drawing a comic"), and the planner then treats activities as covered and never asks the broad question. Activities recall fell from 0.856 to 0.567 and is the largest single part of the recall drop. Late fields lost a little too, because they're asked after readiness: GPA or test scores were never asked in 5 sessions (2 before), and ACT recall fell from 0.917 to 0.333, though only 12 personas have an ACT score. Candidate fixes are not counting a follow-up's activity as coverage, or capping follow-ups.
- **Cost: −13% per session, mostly from recommendations.** By stage, the run total fell $0.96:
  - Recommendations: −$0.90. Three sessions made no Opus call, and each recommendation got cheaper ($0.1256 to $0.1098), because the fixed retriever passes fewer candidates.
  - Replies: −$0.16, from the history cache.
  - Extraction: +$0.10, from the extra turns.

  Among completed sessions alone, cost fell 8%. The cache's own effect shows on replies: on turns 1–11, uncached input fell from 1,110 to 362 tokens and cost per reply from $0.00463 to $0.00364 (−21%), in line with `docs/voice_latency.md`. On turn 12, the first turn after the 20-message window slides, replies write no cache (0 cache-write tokens), so the gate (`history[0].idx == 0`) does its job.
- **Groundedness held** at 0.997 (1250/1254), and no recommended school fell outside the retrieved set (0/304).
- **Retrieval is slower** (p50 118 ms to 290 ms), mostly major matching (64 ms to 196 ms). The simulator was also twice as slow this run (p50 2.1 s to 4.2 s) on the same machine, so part of this may be load. It's still small next to the 29 s recommendation.
- **This run is text only.** It never uses the voice prompt, so voice prompt v4 and its income fallback remain unmeasured.

## Retrieval: gold profile vs end-to-end (ablation)

Scored against `evals/labels/labels.yaml` (12 labeled persona(s) with a non-empty acceptable set). Unjudged top-10 schools count as non-hits; judged-P@10 is precision among judged schools only. The gold − e2e gap is what extraction loses.

| mode | recall@10 gold | recall@10 e2e | nDCG@10 gold | nDCG@10 e2e | judged-P@10 gold | judged-P@10 e2e | unjudged@10 gold / e2e | n |
|---|---|---|---|---|---|---|---|---|
| sql_only | 0.181 | 0.236 | 0.158 | 0.169 | 0.236 | 0.296 | 0 / 26 | 12 / 12 |
| hybrid | 0.441 | 0.460 | 0.436 | 0.414 | 0.433 | 0.394 | 0 / 5 | 12 / 12 |
| hybrid_rerank | 0.602 | 0.521 | 0.564 | 0.451 | 0.556 | 0.491 | 0 / 13 | 12 / 12 |
| hybrid_riasec_rerank | – | – | – | – | – | – | – | 0 (not implemented) |

## Retrieval after the retriever fix (previous run `live-full-1`, re-scored offline)

*Kept from the previous run's write-up. That run used the old retriever. This run (above) uses the fixed one live. Its end-to-end recall (0.521) is below the offline re-score here (0.615), partly because 13 of its 120 hybrid_rerank top-10 slots are schools nobody has labeled, which count as misses. It is a lower bound until those are judged.*

The `live-full-1` conversations ran on the old retriever. After labeling, the benchmark showed that its top 10s broke stated constraints: it silently widened the distance limit, applied no budget when none was given, and let far reaches in. The fix stops silent distance/region widening (it returns fewer schools and says so), allows only one disclosed relaxation (budget, to the bracket default, when fewer than 3 schools fit an impossible cap), uses a bracket-default budget when there is no cap, prices out-of-state publics at the out-of-state estimate, caps far reaches at 1 of 10, and treats "out of state" as a hard home-state exclusion. Both columns below are scored against the **same, final** labels (pool topped up; criteria.md changelog 2026-11-20) by re-running retrieval on the gold profiles and on each session's saved extracted profile, with no LLM calls (`evals/ablation.py --from-run live-full-1`). Unjudged@10 is 0 everywhere.

| mode | recall@10 gold (before → after) | recall@10 e2e (before → after) | nDCG@10 gold | nDCG@10 e2e | judged-P@10 gold | judged-P@10 e2e |
|---|---|---|---|---|---|---|
| sql_only | 0.152 → 0.181 | 0.221 → 0.292 | 0.124 → 0.158 | 0.206 → 0.264 | 0.100 → 0.236 | 0.155 → 0.267 |
| hybrid | 0.164 → 0.441 | 0.295 → 0.589 | 0.133 → 0.436 | 0.226 → 0.540 | 0.117 → 0.433 | 0.175 → 0.492 |
| **hybrid_rerank** | **0.312 → 0.602** | **0.352 → 0.615** | 0.266 → 0.564 | 0.298 → 0.612 | 0.233 → 0.556 | 0.242 → 0.548 |

**Where the gain comes from (and a bias to disclose).** The reviewer ablated the fix on the pre-top-up labels (hybrid_rerank gold / e2e): before 0.337 / 0.352; no silent relaxation + out-of-state + leave-home only 0.479 / 0.468; + far-reach cap 0.515 / 0.504; + bracket-default budget 0.533 / 0.541; both 0.585 / 0.596. The bracket-default budget table is **identical to the labeling rule H2**, and the far-reach cap follows **H4's structure** with different thresholds. Both are defensible counselor defaults, but they make those hard criteria easier to pass by construction, so between a third and a half of the gain (about 36–43% on gold, 45–52% end-to-end, depending on how the two rules' overlap is counted) comes from aligning the system with the grader rather than from independent retrieval quality. The location-honesty changes, which the grader does not mirror, account for the largest single step.

**Caveats specific to this section.** In `live-full-1`, recommendations and groundedness came from the old retriever (this section did not re-run them; this run's headline does, on the fixed retriever). The pool top-up rows are all system picks, so the top-up labeler could tell they came from a system. kenji-hi's acceptable set shrank from 20 to 5 under the unchanged 10–25 rule once the top-up pushed it to 26 schools at S1 ≥ 1.

## Extraction per field

| field | precision | recall | TP | FP | FN |
|---|---|---|---|---|---|
| home_state | 1.000 | 1.000 | 36 | 0 | 0 |
| home_zip | 1.000 | 0.611 | 22 | 0 | 14 |
| gpa | 0.905 | 0.731 | 19 | 2 | 7 |
| sat | 1.000 | 0.769 | 10 | 0 | 3 |
| act | 1.000 | 0.333 | 4 | 0 | 8 |
| income_bracket | 1.000 | 0.944 | 34 | 0 | 2 |
| budget_cap | 1.000 | 0.643 | 9 | 0 | 5 |
| interests | 0.500 | 0.306 | 49 | 49 | 111 |
| interests (any field) | 0.764 | 0.525 | 84 | 26 | 76 |
| dream_without_money | 0.722 | 0.722 | 26 | 10 | 10 |
| intended_majors | 0.825 | 0.750 | 33 | 7 | 11 |
| strengths | 0.925 | 0.789 | 86 | 7 | 23 |
| favorite_subjects | 0.986 | 1.000 | 72 | 1 | 0 |
| activities | 0.846 | 0.567 | 55 | 10 | 42 |
| work_values | 0.775 | 0.431 | 31 | 9 | 41 |
| max_distance_miles | 0.920 | 0.920 | 23 | 2 | 2 |
| regions | 0.808 | 0.600 | 42 | 10 | 28 |
| size_pref | 1.000 | 1.000 | 36 | 0 | 0 |
| setting_pref | 0.971 | 0.917 | 33 | 1 | 3 |
| priorities | 0.838 | 0.803 | 57 | 11 | 14 |

`interests (any field)`: a hidden interest counts as recovered if it fuzzy-matches an extracted item in interests, strengths, activity names, the dream answer or favorite subjects (the extractor often files "good at drawing" under strengths). The strict `interests` row above is unchanged.

## Cost and latency

Total $6.4768 (counselor $6.4768, simulator $0.0000); per turn $0.0069 (Sonnet reply + extraction); per recommendation $0.1098 (Opus + retrieval + groundedness).

| stage | n | p50 ms | p95 ms |
|---|---|---|---|
| sim | 411 | 4206.5 | 12976.3 |
| extract | 411 | 1814.3 | 3102.5 |
| reply_ttft | 411 | 1753.5 | 3457.9 |
| reply_total | 411 | 2629.5 | 4444.2 |
| retrieve | 33 | 289.9 | 1577.9 |
| retrieve.major_match | 33 | 196.2 | 1103.4 |
| retrieve.sql_filter | 33 | 83.3 | 472.0 |
| retrieve.rerank | 33 | 2.1 | 22.6 |
| recommend | 33 | 28780.8 | 32447.2 |
| groundedness | 33 | 26.1 | 95.8 |

## Per persona

| persona | status | turns | groundedness | extraction P / R | coverage | cost |
|---|---|---|---|---|---|---|
| aaliyah-ga | ok | 12 | 1.000 | 0.833 / 0.667 | 0.833 | $0.1884 |
| ana-nv | ok | 12 | 1.000 | 0.889 / 0.615 | 1.000 | $0.1819 |
| austin-ok | ok | 12 | 1.000 | 0.913 / 0.700 | 0.882 | $0.2060 |
| bella-la | ok | 12 | 1.000 | 0.909 / 0.741 | 0.889 | $0.1269 |
| brandon-tn | ok | 10 | 1.000 | 0.760 / 0.655 | 0.765 | $0.2011 |
| claire-ma | ok | 11 | 1.000 | 0.957 / 0.759 | 0.867 | $0.2004 |
| destiny-ms | not_ready | 12 | – | 0.875 / 0.538 | 0.706 | $0.0741 |
| diego-tx | ok | 11 | 1.000 | 0.760 / 0.679 | 0.875 | $0.1829 |
| dylan-wv | ok | 11 | 1.000 | 0.833 / 0.769 | 0.812 | $0.2059 |
| emily-pa | ok | 12 | 1.000 | 0.920 / 0.793 | 0.882 | $0.2136 |
| ethan-vt | ok | 11 | 1.000 | 0.818 / 0.581 | 0.812 | $0.2061 |
| grace-ks | ok | 12 | 0.974 | 0.917 / 0.759 | 0.824 | $0.2103 |
| hannah-mt | ok | 11 | 1.000 | 0.800 / 0.593 | 0.824 | $0.1597 |
| harper-ut | ok | 12 | 1.000 | 0.759 / 0.688 | 0.944 | $0.2127 |
| isabella-fl | ok | 11 | 1.000 | 0.923 / 0.828 | 0.875 | $0.2017 |
| jamal-md | not_ready | 12 | – | 0.842 / 0.516 | 0.765 | $0.0637 |
| jasmine-ny | ok | 11 | 1.000 | 0.792 / 0.679 | 0.625 | $0.2189 |
| jose-nm | ok | 12 | 1.000 | 0.857 / 0.667 | 0.875 | $0.1967 |
| kaitlyn-nd | ok | 12 | 1.000 | 0.929 / 0.520 | 0.875 | $0.2232 |
| kenji-hi | ok | 12 | 1.000 | 0.875 / 0.677 | 1.000 | $0.2188 |
| kevin-mn | ok | 12 | 1.000 | 0.850 / 0.607 | 0.778 | $0.1933 |
| lin-ca | ok | 10 | 0.976 | 0.800 / 0.615 | 0.824 | $0.1958 |
| luis-il | ok | 12 | 1.000 | 0.810 / 0.680 | 0.875 | $0.1855 |
| malik-sc | ok | 12 | 0.975 | 1.000 / 0.731 | 0.867 | $0.2034 |
| marcus-al | ok | 12 | 1.000 | 0.812 / 0.619 | 0.867 | $0.0868 |
| maya-oh | not_ready | 12 | – | 0.818 / 0.750 | 0.833 | $0.0676 |
| megan-ne | ok | 12 | 1.000 | 0.933 / 0.583 | 0.933 | $0.1886 |
| noah-wa | ok | 8 | 1.000 | 0.875 / 0.808 | 0.688 | $0.1436 |
| oliver-or | ok | 11 | 1.000 | 0.880 / 0.733 | 0.875 | $0.2010 |
| priya-nj | ok | 12 | 1.000 | 0.710 / 0.759 | 0.750 | $0.2127 |
| riley-nh | ok | 11 | 1.000 | 0.826 / 0.633 | 0.867 | $0.2055 |
| sam-ia | ok | 9 | 1.000 | 0.850 / 0.680 | 0.882 | $0.1842 |
| sofia-az | ok | 11 | 1.000 | 0.905 / 0.576 | 1.000 | $0.1195 |
| tyler-wy | ok | 12 | 1.000 | 0.783 / 0.667 | 0.824 | $0.1684 |
| tyrell-mi | ok | 12 | 0.977 | 0.783 / 0.692 | 0.938 | $0.2070 |
| zoe-co | ok | 12 | 1.000 | 0.960 / 0.774 | 0.938 | $0.2210 |

## Caveats

- **Internal benchmark, not ground truth.** Labels follow the frozen protocol in `evals/labels/criteria.md` (TREC-style pooling, hard criteria H1–H4, soft rubric S1).
- **LLM-judged labels** — claude-opus-5-5 (LLM judge, blind pool; Ohio State 2->1 for maya-oh by the orchestrator per the size rule). Pass 1 major sets were drafted by the assistant from each persona file and reviewed by the project owner; pass 2 fit scores (S1) were assigned by the model blind (shuffled pool, no source, rank or score) under the frozen rubric, with a one-line rationale per school in `evals/labels/rationales/`. The judge is the same model family as the recommender, so self-preference bias is possible; no human agreement is reported.
- **Simulated students.** Personas are invented. The student is played by a local model (`qwen2.5:7b-instruct` via Ollama), a different model family from the Claude counselor, which makes self-flattering scores less likely. The leak guard counts simulator slips (Headline).
- **Heuristic coverage.** Questions-asked coverage uses keyword matching on the counselor's question sentences (`evals/topics.py`).
- **Interest signal is a lenient, secondary score.** `interests (any field)` and the matching micro totals credit a hidden interest found in strengths, activities, the dream answer or favorite subjects; strict per-field scoring stays the headline. Rule: `evals/README.md` (Extraction metrics).
- **Data limits.** Scorecard public net price is in-state; program earnings are missing for many programs; SAT/ACT ranges exist for under half of schools.
- **Small n.** Edge cases with n = 1 (hannah, megan, bella) are anecdotes, not rates.

