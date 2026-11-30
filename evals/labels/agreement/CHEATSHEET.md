# S1 cheat sheet: scoring soft fit in about 10 seconds per school

Every school you see **already passes the hard rules**: it has a matching major, it's within the family's budget, it's close enough or in the right region, and it's not a long-shot admit. Don't re-check those. Answer one question:

> **Would a sensible counselor put this school on this student's list?**

| Key | Score | When |
|---|---|---|
| `2` | Strong fit | The program leads directly to what the student described, and nothing about the school clashes with what they said they want. |
| `1` | Acceptable | Reasonable, but **one** thing is off: the program is a neighbouring field rather than the one they described, **or** the size or setting is a step away from what they asked for, or it's a bit farther than ideal. |
| `0` | Poor fit | The match is in name only, or the school clearly clashes with something they said. |
| `s` | Unsure | You genuinely can't tell. It's left out of the agreement numbers, so use it rarely. |

Common reasons for a `0`:
- The major technically matches but it's a different emphasis. For example, a theory-heavy architecture program for a kid who wants to build things.
- An online-only or for-profit school for a student who wants campus life.
- A single-sex or religious school the student wouldn't pick given what they said.
- A huge urban campus for someone who said big cities scare them, or a tiny school for someone who wants game days.
- A top student at an open-access college with weak resources for their goal. That's an undermatch.

Tips:
- The student card (interests, dream, size/setting, what they said) is the whole basis for the call. Re-read it when the student changes.
- Net price is already for the student's family income, so don't second-guess affordability.
- You may use what you know about a school. Look something up only if a 1-vs-2 call is genuinely unclear.
- You won't see what the AI scored. That's the point.

Keys: `0` `1` `2` `s` · `b` back · `q` quit (progress is saved after every key, so you can stop and resume).

Run it from the repo root:

```bash
make agree-human RATER=allen
```

Once you finish the last school the run is closed, and re-running just says "done". If you want to change a score afterwards, say so and we'll reopen it rather than editing the JSON by hand.
