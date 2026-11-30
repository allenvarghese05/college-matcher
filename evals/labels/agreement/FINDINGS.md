## Findings (written 2026-11-29, after all four raters finished)

**Models from different families agree at a "fair" level, and two strong models agree most.**
- GPT-6.2 Astra vs Opus: κ 0.38. The two call almost the same share of schools acceptable (57% vs 55%).
- Qwen 2.5 7B vs Opus: κ 0.29. A first Qwen run that saw less of the student card (no GPA, tests, home state or budget) gave 0.21, so part of the early gap was missing information, not judgment.
- So Opus's soft-fit labels are not one model's quirk. But "fair" is not "substantial": judging fit is partly subjective, even for models that know a lot about colleges.

**One student explains much of the model disagreement.**
- bella-la wants fashion merchandising, and most of her schools offer only marketing.
- Opus scored 10 of her 12 sampled schools as acceptable ("adjacent field", which the rubric scores 1).
- GPT scored 11 of 12 as poor fit, and so did the human (10 of 12).
- Leaving bella-la out, Opus vs GPT rises to κ 0.51 (moderate).
- Here Opus is the odd one out, not the human.

**The human rater (the project owner, not a counselor) is furthest from the models: κ 0.01 vs Opus, 0.20–0.25 vs the others.** Three systematic reasons:
1. **School knowledge.** The models mark schools down using things that aren't on the card: a tribal or mission-specific college, a very small school with a thin engineering program, or a weak pre-med environment for a top student. The human judged from the card, as instructed.
2. **Leniency.** The human called 71% of schools acceptable, against 55–57% for Opus and GPT. maya-oh is the clearest case: 9 of 12 rated strong fit by the human, 1 by Opus, 3 by GPT.
3. **Reading "adjacent field" strictly.** On bella-la the human agrees with GPT and not with Opus.

**What this means for the benchmark.**
- The hard criteria (major, budget, distance, admission plausibility) come from data and are unaffected.
- The soft-fit part of the labels, and therefore recall@10 and nDCG@10, measure agreement with one careful judge's view of fit, not an objective truth.
- A second strong model agrees with that judge only fairly to moderately, and a non-expert human doesn't agree with it at all.
- The right next step is a domain expert, a working counselor, scoring a few students with `make agree-human`. The tool is built for that.
