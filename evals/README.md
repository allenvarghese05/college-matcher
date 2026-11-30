# Eval harness

SPEC §10. Everything runs from `backend/` with `uv run`, or through `make`.

| Command | What it does | Cost |
|---|---|---|
| `make eval-replay` | 3 personas, scripted student, committed cassettes (`backend/tests/cassettes/evals`), fixture DB `matcher_evalsmoke_test`. Fails if a persona errors (incl. a stale cassette) or groundedness < 0.95. Runs in CI. | $0 |
| `make eval-record-smoke` | Rebuilds those cassettes offline (`--transport fake`, a heuristic stand-in for Claude). Re-run after any prompt / request / retrieval change. | $0 |
| `CONFIRM=1 make eval-live` | All personas against real Claude, Ollama student by default, recorded to `evals/recordings` (replayable). Prints a cost estimate first; budget guard `EVAL_MAX_COST` (default $8). Uses the dev DB (`--allow-dev-db`). Writes `docs/results.md`. | ~$7.5 |
| `make pool RUNS=<run_id>` | Candidate pools for labeling (`evals/labels/pools/`). Needs `evals/labels/major_sets.yaml` (criteria pass 1). | $0 |
| `make label` | Terminal labeling tool -> `evals/labels/labels.yaml`. | $0 |
| `make recall-gate` | Recall regression gate: retrieval for the 12 labeled students on the committed slice in `evals/bench/` (recorded query vectors), fails on a drop > 0.02 below `baseline.json`. Runs in CI. `ARGS=--update-baseline` after an intended change. | $0 |
| `make recall-gate-export RUN=<run_id>` | Rebuild `evals/bench/` from the full database (needs the embedding model); do this when labels or the Stage A query text change. | $0 |
| `make voice-latency` | Voice reply latency: replays recorded reply requests (6 conversations, up to 10 turns) through the chosen setups (`evals/voice_latency.py` `ARMS`; `ARGS="--arms a,b --baseline a"`) back to back, timing first words, first sentence and whole reply. Writes a new run under `evals/voice_latency/` (`VL_OUT`). Needs the local `evals/recordings/`. See `docs/voice_latency.md`. | ~$0.003 per Sonnet arm-turn, ~$0.0002 per Haiku arm-turn (`voice-latency-1`'s 5 arms × 57 turns ≈ $0.65) |
| `make voice-latency-judge` | Blind Opus 5.5 pairwise check of each setup's replies against the run's baseline on 30 turns (`VL_RUN`; `ARGS="--turns 57 --arms a,b"`). | ~$0.007 per judged reply (120 ≈ $0.85) |
| `make voice-latency-report` | Tables for a run (`VL_RUN`, default the committed `voice-latency-1`; `voice-latency-2` is voice prompt v1 vs v2, `voice-latency-3` v2 vs v3). | $0 |
| `make agree-human RATER=<name>` | Blind second-rater pass over the fixed 122-school sample (`evals/labels/agreement/CHEATSHEET.md`). | $0 |
| `make agree-judge RATER=<name> MODEL=<model> [BASE_URL=… KEY_ENV=…]` | Same sample scored by another model through any OpenAI-compatible API (Ollama by default). The endpoint URL is saved in the committed rater file, so don't put a token in it; keys go in `KEY_ENV`. | $0 local, API cost otherwise |
| `make agree-report` | Pairwise agreement (exact, acceptable, Cohen's kappa) vs the Opus labeler -> `docs/label_agreement.md`. | $0 |
| `uv run python ../evals/report.py --run <id>` | Aggregates a run into `docs/results.md`. | $0 |

Modules: `simulator.py` (student: ollama / claude / scripted + leak guard), `run.py`
(personas through the real orchestrator), `metrics_extraction.py`, `retrieval_eval.py`,
`topics.py` (question-topic heuristics), `labels/pool.py`, `labels/label.py`,
`report.py`, `fake_counselor.py` (offline cassette builder), `db_setup.py`.

## Known approximations

- **H3 home location.** There is no ZIP geocoding table in the project, so `pool.py`
  places the student at the mean lat/long of Scorecard institutions in the same ZIP5,
  else the same ZIP3, else the home state's population centre (`app.retrieval.geo`).
  Distances near the `max_distance_miles × 1.10` cutoff can be off by tens of miles
  (more in large rural states). The retriever measures from the state centre, so the
  two can disagree near the cutoff.
- **H2 tuition** comes from the raw Scorecard CSV (`data/raw/scorecard/`), falling back to
  the DB's `tuition_in_state` / `tuition_out_of_state` when the CSV is absent.
  Reciprocity prices are applied by hand.
- **Questions-asked coverage** is keyword matching on the counselor's question
  sentences (`topics.py`), not NLU.
- **Planned coverage** reads `profile_snapshot.next_topic`, which (since
  `counselor_reply.v2`) is the topic the deterministic planner steered each reply to
  (`app.counselor.context.plan_next_topic`), not the extractor's suggestion.

## Extraction metrics

Strict per-field scoring is the headline (`metrics_extraction.py` docstring: scalar
tolerances, one-to-one fuzzy matching for free-text lists, exact enum lists).

**Interest signal** (secondary, clearly labelled). Strict `interests` undercounts: the
extractor reasonably files "i'm good at drawing" under `strengths` and "fixing bikes"
under `activities`. The report therefore adds a row `interests (any field)`:

- a hidden `interests` item is **recovered** (TP) if it fuzzy-matches (same rule as other
  free-text lists, one-to-one) any extracted item in `interests` ∪ `strengths` ∪
  `activities[].name` ∪ `dream_without_money` ∪ `favorite_subjects`; otherwise FN;
- an extracted `interests` item left unmatched is an FP only if it also matches nothing
  in the hidden profile's same five fields;
- hidden `interests` absent or `[]`: strict rule.

It also reports micro totals with that row substituted for strict `interests`
("interests scored as interest signal"). The strict `interests` row and the strict
micro totals are unchanged. Example (live-pilot-1, maya-oh): hidden
[drawing, fixing bikes, how things are built]; extracted interests [designing things,
art], strengths [drawing, figuring out how stuff works], activities [robotics club,
part-time job at a bike shop fixing bikes] -> strict TP 0 / FP 2 / FN 3, interest
signal TP 2 / FP 0 / FN 1 ("how things are built" is not recovered).
