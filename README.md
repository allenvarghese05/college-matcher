# College Matcher

A voice-and-text college counselor for US high school students. It talks with a student the way a good counselor would, builds a structured profile from the conversation, and recommends real bachelor's programs from the College Scorecard. Every school it recommends was retrieved from the database, and every number on a recommendation (net price, admit rate, test ranges, earnings) is checked against that database before it is shown. Numbers that fail the check are hidden. In conversation the counselor is told not to quote college statistics; that is a prompt rule, not a check.

**Stack:** FastAPI · Claude (Sonnet 5.5 for conversation and extraction, Opus 5.5 for recommendations) · Postgres 16 + pgvector · local embeddings (bge-small) · Deepgram (nova-3 STT, Aura-2 TTS) · React 18 + TypeScript + Tailwind · evals with simulated students and a labeled retrieval benchmark.

<!-- demo video link goes here -->

## Results

From [`docs/results.md`](docs/results.md): a live run of 36 simulated students on the current app (`live-20261201-103918`, 2026-12-01: fixed retriever, at most two follow-up questions, history caching), plus a labeled retrieval benchmark on 12 of them.

| Metric | Value |
|---|---|
| **Groundedness** (claims verified against the database) | **0.997** (1,290 / 1,294) |
| Recommended schools not in the retrieved set | 0 / 322 (enforced by the output schema) |
| Sessions reaching recommendations | 36 / 36 (ready by turn 8, median; one reached only at the 12-turn cap) |
| Profile extraction precision / recall (all fields) | 0.84 / 0.68 |
| **Retrieval recall@10**, hybrid + rerank (gold profile / end-to-end) | **0.60 / 0.48** live (end-to-end is a lower bound: 11 of 120 top-10 slots are unlabeled schools; 0.31 / 0.35 before the retriever fix) |
| Turns per session (mean) | 10.5 |
| Cost per session (mean) | $0.17 (Sonnet turns + one Opus call) |
| Reply time to first token, p50 / p95 | 1.5 s / 3.4 s |
| Retrieval latency, p50 | 0.12 s |
| Recommendation (Opus + retrieval + verification), p50 | 28 s |
| Voice time to first audio, median (7 live Deepgram turns) | 3.1 s (range 2.3–3.3 s) |

Against the previous run (`live-20261130-152135`), which had uncapped follow-ups and asked income last, the follow-up fix (at most two follow-ups, activities always asked, income asked right after the home state) brought every student to recommendations (36 of 36, up from 33; one only at the turn cap) a median two turns sooner, mainly from asking income earlier. Activities recall rose from 0.57 to 0.96. It opened a new gap: grades are rarely asked before the offer now (2 of 36 sessions), so GPA and SAT recall fell from about 0.75 to 0.23, much of it because the harness ends at the offer. End-to-end retrieval recall fell from 0.52 to 0.48, mostly from one student who took back a distance limit in the same sentence, and the extractor kept the limit. Both are the next fixes. History caching saved about 21% per reply in the previous run. Details in `docs/results.md`. The run is text only, so it doesn't test the voice prompt.

*recall@10*: how many of the system's top 10 a judge marked acceptable, out of the most that could be (10, or fewer if fewer schools are acceptable). *nDCG@10*: the same, but rewarding acceptable schools ranked higher. *Gold* runs retrieval on the student's hidden true profile; *end-to-end* runs it on the profile the counselor extracted from the conversation.

**Retrieval ablation** (12 labeled students; fixed retriever re-run offline on the saved profiles of the earlier run `live-full-1`, every top-10 school judged):

| Mode | recall@10 gold | recall@10 end-to-end | nDCG@10 gold |
|---|---|---|---|
| SQL filters only | 0.18 | 0.29 | 0.16 |
| + vector search (interests → majors) | 0.44 | 0.59 | 0.44 |
| + transparent rerank | **0.60** | **0.61** | **0.56** |

In this offline re-score, end-to-end recall (0.61) matches recall on the hidden gold profiles (0.60), so on this benchmark extraction loses little and retrieval is the bigger lever. The live run's lower end-to-end figure (0.48) comes partly from unlabeled schools counted as misses, and partly from the profiles being extracted from different conversations. In the weaker modes end-to-end even scores above gold; with 12 labeled students, treat gaps of this size as noise.

**Read these numbers with the caveats.** The students are invented and played by a local model (Qwen 2.5 7B, a different family from the counselor). The relevance labels were judged by Claude Opus under a frozen rubric, not by a human. The judge saw a shuffled, source-blind pool and left a one-line rationale per school (except the final top-up, which was all system picks, so the labeler could tell their source), but it is the same model family as the recommender. Between a third and a half of the recall gain (about 36–43% on gold profiles, 45–52% end-to-end, depending on how the two rules' overlap is counted) comes from two product rules that mirror the labeling rubric: a default budget per income bracket, and a cap on far reaches. The location-honesty fixes, which the rubric does not mirror, are the largest single step. Full caveats are in [`docs/results.md`](docs/results.md) and [`evals/labels/criteria.md`](evals/labels/criteria.md).

**Label cross-check** ([`docs/label_agreement.md`](docs/label_agreement.md)). Other raters re-scored the soft-fit judgment blind, on a fixed sample of 122 judged schools across all 12 labeled students:

| Rater vs the Opus labels | Same acceptable call | Cohen's κ |
|---|---|---|
| GPT-6.2 Astra | 70% | 0.38 (0.51 without one student) |
| Qwen 2.5 7B (local) | 65% | 0.29 |
| Project owner (human, not a counselor) | 52% | 0.01 |

Models from different families agree fairly, and the strongest pair agrees most. On the one student where they split (fashion interest, marketing-only schools), GPT and the human both disagree with Opus. The human is furthest from all three models, mainly because the models use knowledge about individual schools that isn't on the student card. The hard criteria come from data and are unaffected. But the soft-fit part of the labels, and so recall@10, measure agreement with one careful judge's view of fit, not an objective truth. The next step is a working counselor scoring a sample with the same tool.

## What broke

From [`docs/failure_analysis.md`](docs/failure_analysis.md), the worst cases and their causes:

- **"Like 2,000 miles away" was read as a maximum distance.** For a student who wanted to *leave* Vermont, that cap became the hard rule and his West Coast and mountain regions dropped to a soft preference. 8 of his 10 schools ended up in the East or Midwest, and recall fell from 0.50 on his true profile to 0.12. The profile has no "at least this far" field yet.
- **Major codes are coarser than students' goals.** Industrial design and film production sit inside broad 4-digit codes alongside graphic design and film studies, so the retriever can't tell them apart. The data fix is IPEDS 6-digit completions.
- **Honest "too few" answers cost recall.** An impossible budget returns 4 schools, all acceptable, and still scores 0.40. The metric penalizes that; the product rule stays.
- **The benchmark can't compare rerank weights.** On the full database, large weight changes (stress tests) moved recall by under 0.04 but pulled 4–18 never-judged schools into the top 10s, and those count as misses. Comparing weights needs a top-up labeling pass first; the CI gate doesn't detect weight changes either.
- **Conversation:** the planner skipped the interests question for a student who had already named a major. Half the budget "errors" were the simulated student inventing numbers. All 5 numbers the recommender got wrong were caught by the checker and kept off the results page.

## How it works

```mermaid
flowchart LR
    S[Student<br/>text or voice] --> GW[Voice gateway<br/>Deepgram STT/TTS]
    S --> API[FastAPI]
    GW --> API
    API --> X[Extractor<br/>Sonnet · strict JSON schema]
    API --> C[Counselor reply<br/>Sonnet · streamed]
    API --> P[Planner<br/>what to ask next]
    API --> R[Retriever]
    R --> A[Stage A · interests → majors<br/>pgvector over CIP definitions]
    R --> B[Stage B · hard filters<br/>budget, distance, regions]
    R --> RR[Stage C · weighted rerank<br/>+ admission estimate]
    R --> O[Recommender<br/>Opus · picks only from retrieved IDs]
    O --> G[Groundedness check<br/>every claim vs Postgres]
    G --> UI[Results with citations]
```

**The model chooses and explains; Postgres supplies every number; a deterministic checker verifies.**

- **Conversation.** Sonnet streams the counselor's reply. A separate Sonnet call extracts a profile delta into a strict JSON schema; each field carries a value, a confidence and the student's own words as evidence. A small planner picks the next topic: the "if money weren't involved…" question first, then interests, classes and strengths, activities, home state, money, then distance or regions, size and setting, priorities, and grades and test scores (optional, skipped if already given). After a substantive answer about dreams, interests, strengths or activities it asks one follow-up about that answer before moving on, at most two per conversation (text and voice). If the student says two things that can't both be true ("within an hour of home" and "anywhere out West"), the extractor stores neither and the counselor asks which one they meant. It offers matches only once those are covered, and it honours an early "just show me schools" once it knows home state, income and interests.
- **Retrieval.**
  - **Stage A** embeds the student's interests and dream and matches them to CIP major definitions (the federal codes every college uses to report its majors) with pgvector.
  - **Stage B** applies hard filters in SQL. Budget uses the net price for the family's income bracket, with out-of-state publics priced at the out-of-state estimate. Then distance or regions.
  - **Stage C** reranks with transparent weights (major fit, cost, outcomes, admission fit, size and setting) and a deterministic admission estimator that labels Safety / Target / Reach only when GPA or test scores are known.
- **Honesty over coverage.** When the filters leave too few schools, the system returns fewer and says so ("Only 4 schools match everything you asked for…"). It never quietly widens the distance a student gave. The one allowed relaxation, an impossible budget raised to the bracket default, is disclosed with real numbers.
- **Recommendation.** Opus gets the top candidates and can only pick their IDs (the output schema enumerates them). It writes reasons as structured `{field, value}` claims, and every claim is verified against the database before display.
- **Voice.** Deepgram live STT over a WebSocket, sentence-by-sentence Aura-2 TTS, per-stage time-to-first-audio (TTFA: from the student finishing speaking to the first audio of the reply) instrumentation (t0–t5), and turn-taking built for a real conversation:
  - **Barge-in (on by default):** the student can talk over the counselor. The browser turns the counselor's volume down as soon as it hears speech, and the reply stops once Deepgram's live transcript shows real words that aren't the counselor's own echo, or the voice stays loud for 0.6 s.
  - **No cutting off:** an utterance that trails off ("…and", "um") is held 1.6 s for the rest of the thought (extended while the student keeps talking, 3 s at most). If the student keeps talking before any reply audio, the reply in flight is dropped and the counselor answers everything they said.
  - **Listening sounds:** soft "mhm" / "yeah" clips play in mid-answer pauses (`VOICE_BACKCHANNEL`).
  - **Voice style:** spoken turns add a short, conversational style guide to the counselor's instructions.

  `VOICE_PROVIDER=fake` runs the full voice UI without a Deepgram key. Measured with `make voice-probe` over 7 live turns: median TTFA 3.1 s, of which the counselor's first token is about 2.3 s, the final transcript about 0.1 s and the first TTS audio about 0.45 s. The probe feeds synthetic macOS `say` speech and marks end of speech at the last audio frame, so a real browser's voice-activity detection and Deepgram's 600 ms end-of-speech wait add delay on top, and a trailing-off sentence ("…and") waits up to 3 s for the rest; it doesn't play the audio either, so playback time is near zero.
  **Latency experiments** ([`docs/voice_latency.md`](docs/voice_latency.md), $3.12 over three runs): most of the model's wait is thinking before it speaks. Replaying 57 real turns through five setups in one run, Haiku 5.5 got the first sentence ready in 0.68 s against 1.95 s for today's Sonnet (1.3 s sooner on the same turns) at about 1/20th of the cost. Sonnet with thinking off was 1.0 s sooner. A blind Opus judge showed no significant preference between either and today's replies at 30 turns (a weak test), but both write longer replies (about 8–9 more words on most turns), and the 40-word voice rule already fails on 61% of today's turns. Caching the conversation history didn't change speed but cut cost per turn by 21%, so replies now cache it while the 20-message history window (about 10 exchanges) is still filling (after that the window slides and a cache would never be read back). A second run fixed reply length: voice prompt v2 brought Sonnet's replies from a median of 41 words (58% over 40) to 34 (5% over 40), with the blind judge split 26–25 at 57 turns. Haiku is still over 40 words on half its turns with v2, so the voice model stays Sonnet. v3 added review fixes (the five income ranges read out if a student is unsure, grades reassurance, a safety exception) and held the length when re-timed (4% over 40). The shorter prompts showed a new slip on 3 of 171 replies, the model correcting its own question out loud. v4, now active, adds a rule against it, not yet measured.
- **Observability.** structlog JSON logs per stage with latency, tokens, cache reads/writes and cost. Every turn's metrics are persisted.

Design detail lives in [`docs/SPEC.md`](docs/SPEC.md): decisions log, contracts, ER and class diagrams, retrieval, admission tiers, eval protocol and voice pipeline.

## Evaluation

- **36 personas** ([`evals/personas/`](evals/personas)) with hidden profiles. They span articulate and vague students, low and high income, rural and urban, and edge cases such as impossible budgets, no test scores and undecided majors. Each is played by a local Qwen simulator with a leak guard that flags out-of-character slips and unprompted reveals.
- **Record and replay.** Every Claude call can be recorded to a cassette keyed by request hash. CI replays them at $0, and `make eval-replay` reproduces a 3-persona run offline.
- **Labeled retrieval benchmark.** The procedure is TREC-style pooling (the standard information-retrieval method: judge the union of every system's top results rather than the whole catalogue). Every retrieval mode's top 10 is pooled, on both gold and extracted profiles, together with a stratified sample. Hard criteria (H1–H4) are applied from the data. A soft fit score (S1) is judged blind with a frozen rubric. recall@10, nDCG@10 and judged-precision@10 are reported with the unjudged count.
- **Recall gate in CI.** `make recall-gate` re-runs retrieval for the 12 labeled students on a committed slice of the database (537 schools, recorded query vectors, no model or key). It fails the build if recall@10 drops more than 0.02 below the recorded baseline. Breaking the interests-to-majors step drops recall to 0.34 and fails it. The slice is a proxy: it reproduces full-database recall to within 0.01 on average, and 182 of its 198 top-10 picks match the full database's; the rest differ because some scores are computed relative to the schools available. It can't see schools outside the judged set, rerank-weight changes, or problems in the full dataset.
- **What the benchmark found.** The first labeled run showed that the retriever's top 10 often broke what students had said: it silently widened distance limits, applied no budget at all when the student didn't name one, and let long-shot schools crowd the list. Fixing those behaviours, then re-scoring against the same labels, took recall@10 from 0.31 to 0.60.

## Run it locally

Requirements: Docker, [uv](https://docs.astral.sh/uv/), Node 20.19+. Optional: Ollama with `qwen2.5:7b-instruct` for live evals.

```bash
cp backend/env.example backend/.env      # add ANTHROPIC_API_KEY (and DEEPGRAM_API_KEY for voice)
cp web/env.example web/.env.local
DB_PORT=5433 make db-up                  # Postgres 16 + pgvector
make setup                               # backend deps (Python 3.12 via uv)
make data-sample                         # 200-school sample (the first API start downloads the ~70 MB embedding model)
make dev-api                             # http://localhost:8000
make dev-web                             # http://localhost:5173
```

Full dataset (2,343 bachelor's-granting schools, 67k programs): download the College Scorecard institution and field-of-study CSVs into `data/raw/scorecard/`, run `make data-cip-download`, then `make data`.

| Command | What it does |
|---|---|
| `make test` | 672 backend tests against a dedicated `*_test` database |
| `make agree-human RATER=<name>` / `make agree-report` | blind second-rater pass on the label sample, and the agreement table |
| `make lint` | ruff, ruff format, mypy |
| `make recall-gate` | retrieval recall@10 on the committed bench slice vs `evals/bench/baseline.json` ($0, runs in CI) |
| `make eval-replay` | 3-persona eval from committed cassettes ($0, no key) |
| `CONFIRM=1 make eval-live EVAL_MAX_COST=15` | all 36 personas live, with a hard budget guard; writes `docs/results.md` (needs the full dataset) |
| `make pool RUNS=<run>` / `make label` | labeling workflow |
| `make voice-probe` | live voice round trip against a running API; prints per-stage TTFA (needs `DEEPGRAM_API_KEY`, macOS) |
| `make voice-latency` / `voice-latency-judge` / `voice-latency-report` | voice reply latency experiments: five setups timed on the same recorded turns, blind Opus quality check, report (about $0.65 + $0.85; report is free) |

## Repository layout

```
backend/app/
  api/          REST + voice WebSocket
  counselor/    orchestrator, extractor, planner (context.py), recommender, notices (search_notes.py), prompts/
  retrieval/    embedder, SQL filters, pricing, rerank, admission estimator
  voice/        Deepgram STT/TTS, gateway, TTFA timing
  core/         config, LLM client (record/replay), cost table, logging
  db/           SQLAlchemy models + Alembic migrations
backend/ingest/ Scorecard + CIP loaders, embeddings
web/            React app (chat, voice orb, results)
evals/          personas, simulator, runner, metrics, report, labels/
docs/           SPEC.md, results.md, data_coverage.md
```

`client/` and `server/` are the original v1 prototype, kept for reference.

## Known limitations

- Scorecard data limits: program earnings exist for about 39% of programs (covering ~83% of graduates), and SAT/ACT ranges for under half of schools. These are shown as missing, never guessed.
- Only students are supported. No parent or counselor accounts, no saved lists, not hosted.
- "Far from home" is only partly modelled. The profile has no minimum-distance field.
- The labels come from one LLM judge. Cross-checks with two other model families agree only fairly (κ 0.29–0.38), and a non-expert human doesn't agree with it beyond chance. No domain expert has labeled yet.
