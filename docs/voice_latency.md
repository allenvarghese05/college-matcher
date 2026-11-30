# Voice latency experiments

In a voice conversation the student finishes speaking and then waits. The live voice probe measured that wait (time to first audio) at a median of 3.1 s, and about 2.3 s of it was the counselor model starting to answer (README, Voice). This log records what I tried to shorten the model's part, what worked, what didn't, and what it would cost in quality and money.

**Runs:** `voice-latency-1` (speed, §1–6), `voice-latency-2` and `voice-latency-3` (reply length, §7). For `voice-latency-1`, 2026-11-29: Raw data in `evals/voice_latency/voice-latency-1/`; `make voice-latency-report` re-prints every table below for free. Total spend $1.52: $0.65 for timing, $0.85 for the quality judge, $0.02 for a one-turn smoke test.

## 1. Where the time goes (free, from data already saved)

Before spending anything I read the live run's per-turn logs: 370 counselor replies from 36 text conversations, Sonnet 5.5 at low effort.

| | Typical turn | Slowest 1 in 10 |
|---|---|---|
| First words of the reply | 1.9 s | 3.0 s |
| Whole reply | 2.9 s | 4.1 s |

Two things stood out:
- **Caching already works.** The system prompt (about 1,600 tokens) was read from cache on every turn. The conversation history (about 1,100 tokens) was not cached. Reading 1,100 more tokens takes very little time, so I didn't expect much from caching it.
- **Replies cost about 4 output tokens per word spoken.** That's far more than the words alone need (the experiment below measured about 1.8 tokens per word with thinking off). My guess was that the model "thinks" for about 150 tokens before saying anything, and that this was most of the wait. (Measured below: turning thinking off removed about 105 tokens a turn.)

## 2. The experiment

`evals/voice_latency.py` replays real turns and times each setup on the same turns, in the same run.

- **Inputs.** The live run recorded every reply request exactly as the app sent it: history, the new student message, and the per-turn counselor note. I took 6 conversations (seeded random pick) and up to 10 turns each, 57 turns in total. I swapped in the app's current *voice* system prompt, so every setup is answering a spoken turn.
- **Same run, same turns.** Each turn went to all five setups one after another, in an order that rotates every turn, with nothing running in parallel. Service speed drifts over an hour, so comparing against an older number would be misleading. I compare each turn with itself.
- **What's timed.** The first token of any kind (thinking included), the first words, the first sentence (what text-to-speech actually waits for, using the app's own `SentenceChunker`; for a long opening sentence that is a cut at 12 words, the same as the app), and the whole reply.

| Setup | What changes |
|---|---|
| `sonnet` | Today: Sonnet 5.5, low effort, thinking on (the model decides how much) |
| `sonnet-nothink` | Thinking off (`thinking: between_tools`) |
| `sonnet-cache` | Today, plus a cache breakpoint on the newest student message so the history is cached too |
| `haiku` | Haiku 5.5, low effort, thinking on |
| `haiku-nothink` | Haiku 5.5, thinking off |

## 3. Speed and cost

| Setup | First sentence ready, typical / slowest 1 in 10 | vs today, same turn (median) | Faster than today on | Whole reply | Cost per turn |
|---|---|---|---|---|---|
| `sonnet` (today) | 1.95 s / 2.91 s | | | 2.63 s | $0.0043 |
| `sonnet-nothink` | 0.91 s / 1.23 s | −1.00 s | 49 of 57 turns | 1.59 s | $0.0033 |
| `sonnet-cache` | 2.07 s / 2.98 s | +0.08 s (no gain) | 19 of 57 | 2.66 s | $0.0034 |
| `haiku` | **0.68 s / 1.07 s** | **−1.33 s** | 53 of 57 | 1.09 s | **$0.0002** |
| `haiku-nothink` | 0.84 s / 1.19 s | −1.05 s | 54 of 57 | 1.22 s | $0.0002 |

What the timings show:
- **Thinking was the wait, as guessed.** Today's setup sends its first token at 0.70 s, but that token is thinking; the first spoken word comes at 1.70 s. Turning thinking off cut output from 196 to 91 tokens a turn and the wait by a second.
- **Haiku at low effort hardly thinks.** Its first token and first word are 0.57 s and 0.60 s. Turning its thinking off didn't help (0.84 s vs 0.68 s, inside the noise).
- **Caching the history brought no speed gain.** The first sentence was, if anything, slightly slower (+0.08 s, faster on only 19 of 57 turns), while the first token, the cleanest measure of prompt reading, was level (+38 ms, faster on 26 of 57). It did cut cost by 21% a turn: uncached input fell from 1,065 to 385 tokens. My first guess was right about speed and wrong to dismiss it: it's a cost win, not a latency win.

## 4. Did quality hold?

Faster only counts if the replies are still as good. Two checks:

**Voice style rules (mechanical).** The voice prompt asks for at most about 40 words, one question at the end, and no digits or symbols, since those read badly aloud. The digit check is crude: it also flags names like "4-H", which read fine.

| Setup | Words, typical / long | Over 40 words | Not exactly one question | Digits or symbols |
|---|---|---|---|---|
| `sonnet` (today) | 42 / 52 | 61% | 2% | 7% |
| `sonnet-nothink` | 50 / 68 | 79% | 7% | 11% |
| `sonnet-cache` | 40 / 48 | 49% | 2% | 7% |
| `haiku` | 50 / 64 | 88% | 5% | 11% |
| `haiku-nothink` | 49 / 67 | 75% | 12% | 11% |

The `sonnet-cache` row shows how much these rates move by chance: it gets the same request as today, yet its over-40 rate is 49% against today's 61%. Read against that, the question and digit columns (a few turns each) show no real difference. **Length does:** compared turn by turn with today, Sonnet with thinking off was longer on 48 of 57 turns (median +8 words) and Haiku on 47 of 57 (+9 words), while the same-request row was longer on only 19 (−1 word). **And today's setup already breaks the 40-word rule on 61% of turns**, so the rule isn't holding anywhere.

**Blind judge (Opus 5.5).** On 30 of the turns, Opus saw the last seven messages of the conversation (ending with the counselor note), and two replies in random order, today's and one other, without being told which was which. It picked the better spoken reply or called a tie. Cost $0.85.

| Setup | Better than today | Tie | Worse | n |
|---|---|---|---|---|
| `sonnet-nothink` | 15 | 1 | 14 | 30 |
| `sonnet-cache` | 12 | 11 | 7 | 30 |
| `haiku` | 13 | 0 | 17 | 30 |
| `haiku-nothink` | 13 | 3 | 14 | 30 |

The `sonnet-cache` row is a built-in noise check. It sends the same content as today, plus only a cache marker that doesn't change sampling, so any difference is just the model answering twice. The judge still picked a winner 19 times out of 30, split 12 to 7. It called the other 11 ties, against 0–3 for the other setups, so it does notice when replies differ; it just shows **no significant preference** for today's replies or the faster ones. With 30 turns that is a weak test: a 13–17 split can't rule out Haiku losing as many as 7 in 10 comparisons (it lost 17 of 30; the 95% range on that rate is about 39–73%). (No position bias: the first-shown reply won 53 times and the second 52.) Reading the reasons shows the same kinds of mistakes on both sides: drifting off the note's suggested topic, asking two questions, running long. Haiku's losses included a few that would bother a student more: it once asked for an income range the student had just given, and twice misread what the student said about location. Today's setup had its own slips (guessing a student's town from their zip code, asking a priorities question that was already answered).

## 5. Conclusions

| Change | Speed | Quality | Cost | Verdict |
|---|---|---|---|---|
| Cache the history | No gain | Same content, no change | −21% per turn, inside the window | **Done**, for turns inside the history window |
| Haiku 5.5 | First sentence 1.3 s sooner | No significant judge preference at n=30 (weak test); longer replies; a few misreadings | −96% per turn | **Promising**, not ready: still too long with the new voice prompt (§7) |
| Sonnet, thinking off | 1.0 s sooner | No significant judge preference at n=30; longer replies | −24% per turn | Haiku does the same job faster and cheaper |
| Haiku, thinking off | 1.05 s sooner | Same as Haiku | −96% | No gain over Haiku with thinking on |

Estimated effect on the whole spoken turn (not measured end to end): the probe's 3.1 s wait had about 2.3 s of model time. Taking 1.3 s off that would bring a typical spoken reply to roughly 2 s.

**Done since:** counselor replies (text and voice) now cache the history while the history window is still filling: `LLMClient.stream_text(cache_history=True)` adds the breakpoint on the newest user message (`app.core.llm.with_history_breakpoint`, shared with this harness). The window holds the last 20 turns. After 10 exchanges it slides forward each turn, so the start of the history changes and a cached copy would never be read back. The marker would then only add the 25% cache-write charge. The orchestrator therefore stops adding it once the window no longer starts at the session's first turn (`history[0].idx == 0`), and long conversations keep caching only the system prompt, as before. The −21% was measured on turns inside the window (the harness picks up to 10 turns per conversation), so it applies to those turns, not to every reply. The original five setups are pinned to the voice prompt and request shape `voice-latency-1` used (v1, `sonnet` uncached), so re-running them reproduces that run.

The voice model is not changed yet, on purpose. Switching it changes what students hear, so that decision waits for: (1) a fix for reply length that holds on whichever model is used, which §7 achieved for Sonnet but not Haiku; and (2) a larger blind check on fresh conversations, roughly 100 turns or more, enough to see a real quality difference if there is one.

## 6. Trials and errors

- **The "free" cache had a catch.** My first version cached the history on every reply. The reviewer pointed out that once the 20-message window (about 10 exchanges) starts sliding, the cached prefix changes every turn: each turn would pay the cache-write charge and never read it back, so long conversations would cost *more*. The measurement couldn't have shown this: the harness replays at most 10 turns per conversation, and it groups recorded requests by their first message, so a turn after the window slides would land in a different "conversation" anyway. The cache is now added only while the window still starts at the first turn.
- **The first guess was half right.** I expected caching to be the small lever and thinking the big one. Speed-wise that held. But I nearly left caching out altogether, and it turned out to be the clearest win, just on cost.
- **The output log looked frozen.** The first background run printed nothing for minutes, because Python buffers output when it's redirected to a file. The results file was being written the whole time. The judge run used `python -u`.
- **A one-turn smoke test first** ($0.02) caught nothing, but it confirmed that every setup's settings were accepted (thinking off is spelled differently on Sonnet 5.5 and Haiku 5.5) before 285 calls were spent.
- **Calibrating the judge, and myself.** Without the same-request row I would have read 13–17 as "Haiku is slightly worse". The cache setup doubles as an A/A test that shows how much the judge, and the style checks, move on their own. It caught me too: my first draft quoted today's setup saying "a three point seven" where the no-thinking Sonnet said "A 3.7", as proof that thinking keeps replies speakable. The reviewer pointed out that the same-request setup also said "A 3.7" on that turn. The example was chance, and I took it out.

## 7. Reply length (`voice-latency-2`, 2026-11-30)

The rule "about 40 words at most" failed on 61% of today's turns. Reading the long replies showed why: the prompts themselves asked for long turns.
- The chat prompt says "two to four sentences", and the voice addendum only added "even shorter", so the two rules pulled against each other.
- Two required questions are long on their own. The fixed money question ("If money weren't involved…") is about 20 words. The income question read out all five brackets, about 25 words, which is also hard to follow by ear.
- The rest ran 41–48 words in the same shape: a reaction, a sentence of commentary, then a question carrying a list of options or a caveat ("It's optional and only helps me estimate your chances").

**Voice prompt v2** (`counselor_voice.v2.txt`, the version measured here) says under 35 words and that this replaces the chat length rule. It gives the shape: a few words of reaction, at most one short sentence, then the question, dropping the middle sentence if the question is long. It also says to ask plainly without explaining why (except a few words for income), and to ask income as an open question instead of reading out ranges. The extractor maps a clear amount ("about sixty thousand") to a bracket. Finally, it says "if you're okay sharing" instead of explaining that something is optional, and to say matches are ready once.

**Method.** The same 57 turns as before, with each setup pinning a voice-prompt version, all in one run. The baseline is `sonnet-v1`, the app as it was just before this change (Sonnet with the history cached, prompt v1). Cost: $0.40 for timing, $0.82 for the judge, which compared `sonnet-v2` and `haiku-v2` with `sonnet-v1` on all 57 turns.

| Setup | Words, typical / long | Over 40 words | Not exactly one question | First sentence, typical | Judge vs `sonnet-v1` (better / tie / worse) |
|---|---|---|---|---|---|
| `sonnet-v1` | 41 / 54 | 58% | 0% | 1.96 s | |
| `sonnet-v2` | **34 / 37** | **5%** | 4% | 1.88 s | 26 / 6 / 25 |
| `haiku-v1` | 52 / 69 | 84% | 5% | 0.59 s | not judged |
| `haiku-v2` | 41 / 55 | 51% | 11% | 0.56 s | 30 / 4 / 23 |

- **Sonnet: fixed.** The median reply went from 41 to 34 words and over-40 from 58% to 5%, and the longest 1 in 10 now stop at 37 words. The income question became "roughly what does your family make in a year, if you're okay sharing?" instead of replies of 56–61 words that read out all five brackets. Replies with the fixed money question mostly shrank, from 38–49 words to 33–36. The exception is one that grew from 40 to 44 words, one of v2's three replies over 40.
- **No sign that quality dropped.** The judge split 26 to 25 with 6 ties at n=57, nearly twice the earlier sample, with no position bias (the first-shown reply won 53, the second 51). Where the shorter reply lost, the usual reason was that the longer one reflected the student's words more personally, a link to their interest or a detail they named. That is the sentence v2 trims, so it's the trade-off being made, and the judge didn't penalise it overall. The judge's rubric includes the 40-word rule, so this is a tie under a judge that favours short replies, not proof that the content is equally good; it still picked v1 on 25 turns.
- **35 is a deliberate undershoot.** v2's own "under 35" rule still breaks on 18 of 57 Sonnet turns (32% at 35 words or more), but aiming at 35 is what lands replies under the 40 that matters.
- **Speed and cost didn't move.** Sonnet's output stayed at about 190 tokens, because most of it is thinking, not words.
- **New slips to watch.** The question isn't always last: three times v2 put the income reason after the question. Once, the income ask came out as a statement with no question mark. One reply asked two questions. I didn't tune the prompt again on these same 57 turns, because that would fit it to the test set.
- **Haiku: better, not there.** Over-40 fell from 84% to 51%, and the judge showed no significant preference against `sonnet-v1` (30–23, sign test p≈0.4). The comparison that matters for a switch, Haiku against the shortened Sonnet, wasn't judged. But half its replies still break the rule, it misses the one-question rule more (11%), and several of its losses were about following the note: offering matches when the note said not to, or drifting to a different topic. Switching would need a Haiku-specific length fix and a check on fresh conversations.

**The review found what the replay couldn't test, so v3 is active, not v2.** Readiness for matches needs an income bracket, and the extractor skips vague answers. A student asked "roughly what does your family make?" may say "not sure" or "middle class", and v2 gave no way forward from there. The replay can't show this, because every recorded student answered v1's bracket question. The review also found smaller problems with v2:
- Its "never read out a list" rule also covered size, setting and priorities.
- It dropped the reassurance that grades are optional, which cost it one judged turn.
- "Don't repeat that matches are ready" once skipped an offer the counselor note asked for.
- It had no exception for a student in danger.

**Voice prompt v3** (`counselor_voice.v3.txt`) keeps v2's length rules and changes these:
- If the student is unsure about income, read the five income ranges in words. They match the extractor's brackets exactly, so a range the student picks always maps to one.
- Only the income ranges are held back; other options can still be listed.
- A few words of reassurance for GPA and test scores ("they're optional, they just help me guess your chances").
- Matches are offered in a few words, but when to offer them is left to the base prompt.
- The length limit doesn't apply when a student may be in danger.

**v3 timed against v2 (`voice-latency-3`, $0.38).** Same 57 turns, baseline `sonnet-v2`.

| Setup | Words, typical / long | Over 40 words | Not exactly one question | First sentence, typical |
|---|---|---|---|---|
| `sonnet-v2` | 34 / 39 | 7% | 4% | 1.84 s |
| `sonnet-v3` | 33 / 38 | 4% | 2% | 1.57 s |

- **v3 holds the length.** The turns that ask for grades were the worry, because the reassurance adds words. v3 asked for grades on five of the six such turns, at 30–39 words, and was shorter than v2 on two of them (v2's longer one at (4,7) includes its self-correction). v2 itself measured 5% over 40 in `voice-latency-2` and 7% here, so a few points either way is run-to-run noise. v3's first sentence was also sooner, faster on 40 of 57 turns (median −0.17 s, sign test p≈0.003). Output length didn't change (about 185 tokens), so I can't explain it and don't claim it.
- **A new slip: correcting itself out loud.** Three of the 114 replies in this run ended with the model fixing itself aloud ("Wait, that's two questions. Let me ask just one: …"), twice from v2 and once from v3. None of the 114 Sonnet v1 replies across the two earlier runs did this, but neither did v2 on its 57 turns in `voice-latency-2`. So across all v2 and v3 replies it's 3 of 171, about 1 in 57, and the link to the stricter wording is a likely explanation, not a proven one. Two of the cases stacked two separate questions ("what's your role on the team, and what's something you've built?"), which the base prompt already forbids, and the model then caught itself. One was GPA and test scores, a pair the base prompt explicitly asks for together. Either way, in voice the student hears the correction. **Voice prompt v4** (`counselor_voice.v4.txt`, now active) is v3 plus one bullet. It names exactly the two pairs that count as one question (classes and strengths, GPA and test scores), says any other second question is a second question, and says never to correct or comment on your own reply out loud. The list is closed on purpose: an open "two linked parts, like…" would invite the stacked questions behind two of the three cases. **v4 is not measured.** At about 1 in 57, 57 turns can't show whether the slip is gone. The 2026-11-30 live re-run can't either: it is text only, so it never uses the voice prompt. Checking v4 needs a voice-source run, about 450 replies, counting replies with a correction like this (the `sonnet-v4` setup is in the harness for a replay check too).
- The income fallback can only be checked with fresh conversations.

## Limits

- Replayed student answers were given to v1's questions. A changed question, like v2's open income question, gets no real answer in the replay.
- Both runs reuse the same 57 turns from 6 text conversations by simulated students, replayed with the voice prompt; real spoken transcripts are messier.
- Model time only. Speech-to-text and text-to-speech weren't re-measured (they need a live spoken session), and the end-to-end saving is an estimate.
- One run at one time of day. Service speed varies, which is why every number compares setups within this run.
- The recorded requests (`evals/recordings/`) are gitignored, so re-running needs a local copy of the live run; `report` works from the committed data.
