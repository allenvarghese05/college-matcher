# College Matcher v2 — eval results

> **Internal benchmark, not ground truth.** Simulated students (made-up personas), relevance labels judged by an LLM (not a human), and Scorecard data limits. See Caveats.

Run `live-20261201-103918` · mode **record** · transport `anthropic` · simulator `qwen2.5:7b-instruct` · reply/extract `claude-sonnet-5-5` · recommend `claude-opus-5-5` · embedder `BAAI/bge-small-en-v1.5` · git `0e45ec1215` · 2026-12-01

Personas: **36** (ok 36)

## Headline

| Metric | Value |
|---|---|
| **Groundedness** (verified claims / all claims) — lead metric | **0.997** (1290/1294) |
| Hallucinated-school rate (recs not in retrieved set) | 0.000 (0/322) |
| Extraction precision / recall (micro, all fields) | 0.837 / 0.681 |
| Extraction precision / recall (micro, `interests` scored as interest signal across fields — see Caveats) | 0.870 / 0.726 |
| Questions-asked coverage (planned via next_topic) | 0.857 (0.706) |
| recall@10 gold / e2e (hybrid_rerank) | 0.602 / 0.479 |
| Sessions reaching recommendations | 36/36 |
| Turns per session (mean / max) | 10.5 / 12 |
| Cost per session (mean) | $0.1739 |
| Simulator guard: multi-leak messages / character breaks / unasked reveals | 2 / 0 / 33 (of 377 messages) |

## What changed since the previous run (`live-20261130-152135`, 2026-11-30)

This run measures the follow-up fix (merge `0e45ec1`):
- at most two follow-ups per session;
- the activities question is always asked once, naming any activity already mentioned;
- money is asked right after the home state instead of last (`counselor_reply.v5`).

The eval harness also changed. It now stops at the later of two turns after readiness and the counselor's offer of matches, still within 12 turns. With money now before the location, size and priorities questions, stopping two turns after readiness would have cut sessions off before them. Same 36 personas, Ollama simulator and settings. One run each, with a stochastic simulator, so read small differences as noise.

| | previous run | this run |
|---|---|---|
| Sessions reaching recommendations | 33 / 36 | 36 / 36 (35 offered by the counselor) |
| Turn the student became ready (median, 1-based) | 10 | 8 |
| Income first asked (median turn) | 9 | 7 |
| Follow-ups per session (mean / max) | 2.4 / 4 | 2.0 / 2 |
| Activities topic planned | 13 / 36 | 36 / 36 |
| Academics (GPA, SAT/ACT) planned before the offer | 30 / 36 | 2 / 36 |
| Grades mentioned by the counselor (any turn / only the last) | 25 / 4 | 20 / 14 |
| Work values planned | 13 / 36 | 3 / 36 |
| Sessions ending at the 12-turn cap | 22 | 2 |
| Turns per session (mean) | 11.4 | 10.5 |
| Extraction precision / recall | 0.851 / 0.676 | 0.837 / 0.681 |
| Activities recall | 0.567 | 0.959 |
| GPA / SAT recall | 0.731 / 0.769 | 0.231 / 0.231 |
| Work values recall | 0.431 | 0.236 |
| Questions-asked coverage | 0.852 | 0.857 |
| recall@10 gold / e2e (hybrid_rerank) | 0.602 / 0.521 | 0.602 / 0.479 |
| Cost per session (all / completed only) | $0.1799 / $0.1900 | $0.1739 / $0.1739 |

"Planned" counts the planner's hint for a turn; "mentioned" uses keyword matching on the counselor's text (`evals/topics.py`).

- **Readiness is back.** Every student reached recommendations, a median two turns earlier (turn 8), mainly because money is now asked earlier. Only 2 sessions hit the turn cap, down from 22. One of them, tyler-wy, never got an offer; the harness asked for recommendations at the cap.
- **Activities recovered.** The activities question was planned in every session, and recall rose from 0.567 to 0.959. Precision fell from 0.846 to 0.769, likely because a broader answer brings in items the persona's hidden profile doesn't list.
- **New gap: grades and work values.** In the previous run, academics was usually planned on the turn right after money (27 of 30 sessions), while the counselor waited for the profile to catch up. With money earlier, that turn now goes to the distance question (25 of 35) or size and setting (8). Academics is now rarely planned before the offer (2 of 36 sessions), and work values once.
  - The counselor still mentions grades in 20 sessions. In 14 of them that happens only on the last turn, usually inside the offer ("would you like to share your GPA…"), and the harness ends before the student can answer. GPA and SAT recall fell to 0.231.
  - Much of this is the harness: a real student can keep talking after the offer. But a student who takes their matches at the offer now gives no GPA, so Safety / Target / Reach labels are left off more often.
  - Candidate fix: ask academics once before the offer, then re-run.
- **End-to-end retrieval fell (0.521 to 0.479), mostly from two of the 12 labeled personas.** jose-nm fell 0.375 and maya-oh 0.25. luis-il also fell (0.50 to 0.40), while ethan-vt and megan-ne rose; the other seven are unchanged. It is not the missing GPAs. jose-nm's GPA is the same in both runs and maya-oh has none in either. The three personas who lost their GPA kept or improved their recall.
  - **jose-nm (0.50 to 0.12):** in one message he said he'd stay "within an hour or two of home", then that he's open to anywhere in the West. This is a scripted self-contradiction in his persona, and it didn't come out in the previous run. The extractor kept a 120-mile cap alongside the West region, and the cap filtered out good programs. Extractor fix: a later statement should replace an earlier one, even within one message.
  - **maya-oh (0.50 to 0.25):** the previous run captured her budget cap ($22,000 a year) but not her income. This run captured her income (48–75k) but never asked what the family can pay, and her persona reveals the cap only when asked directly. So the bracket-default budget applied instead of her real one.
  - 11 of the 120 end-to-end top-10 slots are unlabeled (13 before), so this recall is a lower bound.
- **Cost is about the same per session, $0.17 (−3%).** Sessions are shorter, but every session now pays for a recommendation. Each recommendation got slightly cheaper ($0.1098 to $0.1039). Among completed sessions alone, cost fell 8.5%.
- **Retrieval latency is back to normal**, p50 119 ms (290 ms in the previous run). That is consistent with the earlier note that the slowdown was machine load. The simulator is still slower than in `live-full-1` (p50 3.1 s against 2.1 s).
- **Groundedness held** at 0.997 (1,290 / 1,294), and no recommended school fell outside the retrieved set (0 / 322).
- **This run is text only.** Voice prompt v4 and its income fallback are still unmeasured.

The comparison with `live-full-1` (old retriever, no follow-ups) is in the previous version of this file: `git show e461cc8:docs/results.md`.

## Retrieval: gold profile vs end-to-end (ablation)

Scored against `evals/labels/labels.yaml` (12 labeled persona(s) with a non-empty acceptable set). Unjudged top-10 schools count as non-hits; judged-P@10 is precision among judged schools only. The gold − e2e gap is what extraction loses.

| mode | recall@10 gold | recall@10 e2e | nDCG@10 gold | nDCG@10 e2e | judged-P@10 gold | judged-P@10 e2e | unjudged@10 gold / e2e | n |
|---|---|---|---|---|---|---|---|---|
| sql_only | 0.181 | 0.241 | 0.158 | 0.202 | 0.236 | 0.229 | 0 / 19 | 12 / 12 |
| hybrid | 0.441 | 0.446 | 0.436 | 0.407 | 0.433 | 0.471 | 0 / 4 | 12 / 12 |
| hybrid_rerank | 0.602 | 0.479 | 0.564 | 0.474 | 0.556 | 0.551 | 0 / 11 | 12 / 12 |
| hybrid_riasec_rerank | – | – | – | – | – | – | – | 0 (not implemented) |

## Retrieval after the retriever fix (run `live-full-1`, re-scored offline)

*Kept from an earlier write-up. `live-full-1` used the old retriever; this run (above) uses the fixed one live. Its end-to-end recall (0.479) is below the offline re-score here (0.615), partly because 11 of its 120 hybrid_rerank top-10 slots are schools nobody has labeled, which count as misses. It is a lower bound until those are judged.*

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
| home_zip | 1.000 | 0.722 | 26 | 0 | 10 |
| gpa | 0.857 | 0.231 | 6 | 1 | 20 |
| sat | 1.000 | 0.231 | 3 | 0 | 10 |
| act | 1.000 | 0.250 | 3 | 0 | 9 |
| income_bracket | 0.944 | 0.944 | 34 | 2 | 2 |
| budget_cap | 1.000 | 0.429 | 6 | 0 | 8 |
| interests | 0.557 | 0.369 | 59 | 47 | 101 |
| interests (any field) | 0.819 | 0.650 | 104 | 23 | 56 |
| dream_without_money | 0.722 | 0.722 | 26 | 10 | 10 |
| intended_majors | 0.806 | 0.659 | 29 | 7 | 15 |
| strengths | 0.870 | 0.734 | 80 | 12 | 29 |
| favorite_subjects | 0.946 | 0.972 | 70 | 4 | 2 |
| activities | 0.769 | 0.959 | 93 | 28 | 4 |
| work_values | 0.944 | 0.236 | 17 | 1 | 55 |
| max_distance_miles | 0.875 | 0.840 | 21 | 3 | 4 |
| regions | 0.882 | 0.643 | 45 | 6 | 25 |
| size_pref | 1.000 | 1.000 | 36 | 0 | 0 |
| setting_pref | 0.970 | 0.889 | 32 | 1 | 4 |
| priorities | 0.845 | 0.845 | 60 | 11 | 11 |

`interests (any field)`: a hidden interest counts as recovered if it fuzzy-matches an extracted item in interests, strengths, activity names, the dream answer or favorite subjects (the extractor often files "good at drawing" under strengths). The strict `interests` row above is unchanged.

## Cost and latency

Total $6.2594 (counselor $6.2594, simulator $0.0000); per turn $0.0067 (Sonnet reply + extraction); per recommendation $0.1039 (Opus + retrieval + groundedness).

| stage | n | p50 ms | p95 ms |
|---|---|---|---|
| sim | 377 | 3141.5 | 7852.0 |
| extract | 377 | 1904.0 | 2890.3 |
| reply_ttft | 377 | 1473.2 | 3384.5 |
| reply_total | 377 | 2477.5 | 4348.6 |
| retrieve | 36 | 119.1 | 282.6 |
| retrieve.major_match | 36 | 67.5 | 200.2 |
| retrieve.sql_filter | 36 | 35.3 | 154.6 |
| retrieve.rerank | 36 | 0.8 | 10.0 |
| recommend | 36 | 28063.8 | 33974.9 |
| groundedness | 36 | 21.7 | 112.5 |

## Per persona

| persona | status | turns | groundedness | extraction P / R | coverage | cost |
|---|---|---|---|---|---|---|
| aaliyah-ga | ok | 10 | 1.000 | 0.800 / 0.533 | 0.833 | $0.1710 |
| ana-nv | ok | 11 | 1.000 | 0.905 / 0.731 | 0.941 | $0.1698 |
| austin-ok | ok | 11 | 1.000 | 0.846 / 0.733 | 0.824 | $0.1920 |
| bella-la | ok | 10 | 1.000 | 1.000 / 0.741 | 0.778 | $0.1082 |
| brandon-tn | ok | 10 | 1.000 | 0.900 / 0.621 | 0.824 | $0.1925 |
| claire-ma | ok | 10 | 1.000 | 0.826 / 0.655 | 0.933 | $0.1883 |
| destiny-ms | ok | 10 | 1.000 | 0.944 / 0.654 | 0.941 | $0.1106 |
| diego-tx | ok | 9 | 0.977 | 0.680 / 0.607 | 0.750 | $0.1638 |
| dylan-wv | ok | 10 | 1.000 | 0.900 / 0.692 | 0.812 | $0.1843 |
| emily-pa | ok | 11 | 1.000 | 0.917 / 0.759 | 0.882 | $0.2042 |
| ethan-vt | ok | 8 | 1.000 | 0.645 / 0.645 | 0.625 | $0.1855 |
| grace-ks | ok | 11 | 0.974 | 1.000 / 0.690 | 0.882 | $0.1924 |
| hannah-mt | ok | 10 | 1.000 | 0.783 / 0.667 | 0.941 | $0.1531 |
| harper-ut | ok | 11 | 1.000 | 0.821 / 0.719 | 0.833 | $0.2110 |
| isabella-fl | ok | 10 | 1.000 | 0.846 / 0.759 | 0.812 | $0.1857 |
| jamal-md | ok | 11 | 1.000 | 0.947 / 0.581 | 0.941 | $0.1419 |
| jasmine-ny | ok | 11 | 1.000 | 0.840 / 0.750 | 0.875 | $0.2275 |
| jose-nm | ok | 12 | 1.000 | 0.783 / 0.667 | 0.938 | $0.1225 |
| kaitlyn-nd | ok | 11 | 1.000 | 0.900 / 0.720 | 0.875 | $0.1969 |
| kenji-hi | ok | 10 | 1.000 | 0.826 / 0.613 | 0.938 | $0.1904 |
| kevin-mn | ok | 10 | 1.000 | 0.850 / 0.607 | 0.833 | $0.1759 |
| lin-ca | ok | 10 | 1.000 | 0.850 / 0.654 | 0.882 | $0.1842 |
| luis-il | ok | 10 | 1.000 | 0.500 / 0.480 | 0.312 | $0.1796 |
| malik-sc | ok | 11 | 1.000 | 0.952 / 0.769 | 0.933 | $0.1889 |
| marcus-al | ok | 11 | 1.000 | 0.765 / 0.619 | 0.867 | $0.0616 |
| maya-oh | ok | 11 | 1.000 | 0.750 / 0.625 | 0.944 | $0.2010 |
| megan-ne | ok | 11 | 1.000 | 0.773 / 0.708 | 0.933 | $0.1809 |
| noah-wa | ok | 10 | 1.000 | 0.913 / 0.808 | 0.875 | $0.1430 |
| oliver-or | ok | 11 | 1.000 | 0.778 / 0.700 | 0.812 | $0.1335 |
| priya-nj | ok | 10 | 0.975 | 0.727 / 0.828 | 0.812 | $0.1945 |
| riley-nh | ok | 10 | 1.000 | 0.870 / 0.667 | 0.933 | $0.1907 |
| sam-ia | ok | 10 | 1.000 | 0.947 / 0.720 | 0.824 | $0.1829 |
| sofia-az | ok | 11 | 1.000 | 0.955 / 0.636 | 0.944 | $0.1589 |
| tyler-wy | ok | 12 | 1.000 | 0.909 / 0.741 | 0.941 | $0.2074 |
| tyrell-mi | ok | 11 | 0.977 | 0.739 / 0.654 | 0.875 | $0.1944 |
| zoe-co | ok | 11 | 1.000 | 1.000 / 0.774 | 0.938 | $0.1902 |

## Caveats

- **Internal benchmark, not ground truth.** Labels follow the frozen protocol in `evals/labels/criteria.md` (TREC-style pooling, hard criteria H1–H4, soft rubric S1).
- **LLM-judged labels** — claude-opus-5-5 (LLM judge, blind pool; Ohio State 2->1 for maya-oh by the orchestrator per the size rule). Pass 1 major sets were drafted by the assistant from each persona file and reviewed by the project owner; pass 2 fit scores (S1) were assigned by the model blind (shuffled pool, no source, rank or score) under the frozen rubric, with a one-line rationale per school in `evals/labels/rationales/`. The judge is the same model family as the recommender, so self-preference bias is possible; no human agreement is reported.
- **Simulated students.** Personas are invented. The student is played by a local model (`qwen2.5:7b-instruct` via Ollama), a different model family from the Claude counselor, which makes self-flattering scores less likely. The leak guard counts simulator slips (Headline).
- **Heuristic coverage.** Questions-asked coverage uses keyword matching on the counselor's question sentences (`evals/topics.py`).
- **Interest signal is a lenient, secondary score.** `interests (any field)` and the matching micro totals credit a hidden interest found in strengths, activities, the dream answer or favorite subjects; strict per-field scoring stays the headline. Rule: `evals/README.md` (Extraction metrics).
- **Data limits.** Scorecard public net price is in-state; program earnings are missing for many programs; SAT/ACT ranges exist for under half of schools.
- **Small n.** Edge cases with n = 1 (hannah, megan, bella) are anecdotes, not rates.

