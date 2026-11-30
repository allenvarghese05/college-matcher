# Failure analysis

Where College Matcher does worst, and why.

**Sources.**
- The live run of 36 simulated students (`live-full-1`, see `docs/results.md`).
- The current retriever re-run on the 12 labeled students' saved profiles (`evals/ablation.py --from-run live-full-1`). It reproduces recall@10 of 0.602 on gold profiles and 0.615 end-to-end (the README rounds these to 0.60 / 0.61).

Every number below comes from those files. Some causes are fixed; for the rest, the likely fix is named.

## Retrieval: the worst students

recall@10 for hybrid + rerank, the current retriever. Gold = the student's hidden true profile; end-to-end = the profile the counselor extracted.

| Student | Gold | End-to-end | Main cause |
|---|---|---|---|
| ethan-vt | 0.50 | **0.12** | "2,000 miles away" stored as a maximum distance |
| maya-oh | **0.25** | 0.25 | Industrial design is lost inside a broad major code |
| kenji-hi | **0.40** | 0.80 | Film production and film studies share one code |
| bella-la | 0.40 | 0.40 | Only 4 schools returned, on purpose (impossible budget) |
| all 12 (mean) | 0.60 | 0.61 | |

### 1. A distance meant as "at least" was read as "at most" (ethan-vt)

Ethan wants to get away from Vermont: the West Coast or the mountains. His first message says he'd like to be "like 2,000 miles away".
- The extractor stored that as `max_distance_miles = 2000`.
- When a student gives both a distance and regions, distance is the hard rule and regions drop to a soft preference (`sql_filters.py`). A 2,000-mile radius around Vermont (×1.10 for rough numbers) takes in most of the country east of the Rockies, and even reaches Spokane.
- 8 of his 10 schools ended up in the East or Midwest (New York, Pennsylvania, Ohio, Minnesota, Wisconsin, Arkansas). Only two were in Washington, the West Coast he asked for. Recall fell from 0.50 on his true profile to 0.12.

**Root cause:** the profile has no minimum-distance field (a known limitation in the README), and the extractor maps any distance it hears to a maximum.

**Fix:** add a "far from home" or minimum-distance field and an extractor rule that "N miles away" isn't a cap. Until then, a cheap guard is to treat regions as the hard rule when a stated maximum distance is very large (say over 1,000 miles) and regions were also given.

### 2. Major codes are coarser than students' goals (maya-oh, kenji-hi)

Scorecard reports programs by 4-digit CIP code.
- Maya wants industrial design. Stage A correctly picks 50.04 *Design and Applied Arts*, but that code also holds graphic, interior and fashion design.
- Kenji wants film production. 50.06 *Film/Video and Photographic Arts* also holds academic film studies.

The labeler could tell the difference, and kept only the strong-fit (S1 = 2) schools for both, because more than 25 schools were acceptable (criteria.md, the 10–25 rule). The retriever can't tell them apart. So it returns schools with the right code but the wrong emphasis: mechanical engineering plus graphic design for Maya, film studies for Kenji.

**Fix:** IPEDS Completions reports degrees by 6-digit CIP (50.0404 *Industrial and Product Design*, 50.0602 *Cinematography and Film/Video Production*). Joining it would let Stage A match the exact program. This is a data addition, not a model change.

### 3. Honest "too few" answers cost recall (bella-la)

Bella's family can manage $2,000 a year, which is below any realistic net price.
- The retriever relaxes once to the bracket default, discloses it, and returns only the 4 schools that fit.
- All 4 are acceptable. But recall divides by min(10, number acceptable) = 10, so she scores 0.40.

This is a deliberate trade-off: returning fewer schools and saying why is a product rule ("honesty over coverage"). The metric penalizes it.

### 4. The benchmark can't compare rerank weights

Whether the reranker's weights are well chosen is still an open question. I stress-tested it with large weight changes on the full database and counted how many top-10 schools had never been judged (criteria.md counts those as misses). These were one-off runs, not a committed script: `app.retrieval.rerank.BASE_WEIGHTS` was patched in-process, then `evals/recall_gate.py`'s `run_top10` and `score` ran against the full database with the real embedder and the saved end-to-end profiles.

| Weights | recall@10 gold / end-to-end | Never-judged schools in the top 10s (gold / e2e) |
|---|---|---|
| current | 0.602 / 0.615 | 0 / 0 |
| major fit set to 0 | 0.623 / 0.625 | 7 / 4 |
| major fit 0, outcomes 0.6 | 0.608 / 0.638 | 9 / 4 |
| size and setting only | 0.592 / 0.631 | 17 / 18 |

- Recall moved by less than 0.04 either way. But every variant pulled in schools nobody ever judged, so its recall is a floor, not a measurement.
- So the current labels can't say whether other weights are better or worse. Comparing weights needs a top-up labeling pass on the new schools first (the same blind procedure as criteria.md's pool top-up).
- The CI recall gate has the same blind spot. It runs on the judged schools only, so a weight change that brings in outside schools barely moves it. Breaking Stage A, by contrast, drops recall to 0.34 and fails the gate.

## Conversation and extraction

### 5. The planner skipped interests for a student who named a major (luis-il)

Luis switched to Spanish two turns in. The counselor followed him in Spanish for the rest of the conversation, which is the right behavior.
- He had already said "supply chain stuff". The planner counts a stated major as covering the interests topic, so it never asked what he enjoys.
- His profile ended with no interests at all, and his extraction recall was the lowest in the run (0.44).
- Retrieval still did reasonably (0.50), because his major carried Stage A.

**Fix:** treat interests as covered only when the interests field itself has something. A one-line change in the planner's topic-to-field map (`context.py`).

### 6. Budget extraction is 0.71 precision / 0.71 recall, and half of that is the simulator

- **4 false positives:** the simulated student stated a budget their hidden profile didn't have ("Maybe fifty thousand?", "probably somewhere around $50k max"). The extractor recorded what was said, which is correct. The simulator's leak guard flags unasked reveals of hidden facts, but not invented ones.
- **4 false negatives:** the student never stated their cap. Income bracket was extracted for all 36 students, so the bracket-default budget still applies.

**Fix:** extend the simulator guard to flag invented numbers. Have the counselor ask for a cap explicitly before offering matches.

### 7. Strict interests recall is 0.28, mostly a scoring artifact

The strict metric needs the extracted interest to match the hidden one: "horses" vs "working with animals", "astronomy" vs "black holes". Counting a hidden interest found anywhere in the profile (strengths, activities, dream, classes) gives 0.53. Luis's empty interests (item 5) is the one real miss.

## Groundedness: failures that were caught

5 of 1,504 claims failed verification, and every one was hidden before display:
- three program earnings figures (one off by exactly $1,000, so a transcription slip);
- two ACT ranges off by one point.

The two ACT ranges and the $1,000 slip look like misreading a figure it was given. The other two earnings misses ($217,973 vs $268,121; $113,620 vs $67,771) are far enough off that the model probably quoted another program's or another scope's figure. Either way, the deterministic checker flagged them, and the results page only shows verified claims. That case is exactly what the checker is for.

## What's fixed, what isn't

| Issue | Status |
|---|---|
| Silent distance widening, no default budget, far reaches crowding the list | Fixed before this analysis (retriever fix, README) |
| Minimum distance / "far from home" | Open. Guard or new field (item 1) |
| CIP-4 granularity | Open. Needs IPEDS 6-digit completions (item 2) |
| Planner skips interests after a major | Open. One-line fix (item 5) |
| Simulator invents budgets | Open. Guard extension (item 6) |
| Retrieval regressions going unnoticed | **Partly guarded:** `make recall-gate` runs in CI. It catches losses among judged schools, not weight changes or outside schools (item 4) |
| Comparing rerank weights | Open. Needs a top-up labeling pass (item 4) |
