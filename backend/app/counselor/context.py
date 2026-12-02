"""Deterministic helpers shared by the counselor prompts: profile rendering and topics."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal, NamedTuple

from app.schemas import (
    NextTopic,
    ProfileDelta,
    ProfileField,
    StudentProfile,
    Unclear,
    conflict_group,
)

# The planner's hint: a NextTopic, or "follow_up" / "clarify" (planner-only; the extractor
# never picks them).
PlannerTopic = NextTopic | Literal["follow_up", "clarify"]

Role = Literal["user", "assistant"]


@dataclass(frozen=True)
class HistoryTurn:
    idx: int
    role: Role
    text: str


# Topic -> profile fields that cover it (intake order, SPEC §8).
TOPIC_FIELDS: dict[NextTopic, tuple[str, ...]] = {
    "dream_without_money": ("dream_without_money",),
    "interests": ("interests", "intended_majors"),
    "strengths": ("strengths",),
    "favorite_subjects": ("favorite_subjects",),
    "activities": ("activities",),
    "work_values": ("work_values",),
    "academics": ("gpa", "sat", "act"),
    "money": ("income_bracket",),
    "location": ("home_state",),
    "size_setting": ("size_pref", "setting_pref"),
    "priorities": ("priorities",),
}

REGION_VOCAB = frozenset(
    {
        "northeast",
        "midwest",
        "south",
        "west",
        "new_england",
        "mid_atlantic",
        "east_north_central",
        "west_north_central",
        "south_atlantic",
        "east_south_central",
        "west_south_central",
        "mountain",
        "pacific",
        "out_of_state",
    }
)

US_STATES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV "
    "NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR".split()
)


STATE_NAMES: dict[str, str] = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "washington dc": "DC", "washington d.c.": "DC", "florida": "FL", "georgia": "GA",
    "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA",
    "kansas": "KS", "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT",
    "virginia": "VA", "washington": "WA", "west virginia": "WV", "wisconsin": "WI",
    "wyoming": "WY", "puerto rico": "PR",
}  # fmt: skip


def to_usps(text: str) -> str | None:
    """'oh' / 'Ohio' / ' new york ' -> USPS code; None if not a US state."""
    s = " ".join(text.strip().split())
    if len(s) == 2 and s.upper() in US_STATES:
        return s.upper()
    return STATE_NAMES.get(s.lower())


def _known(f: ProfileField[Any]) -> bool:
    return f.known and f.confidence > 0


def compact_profile(profile: StudentProfile) -> dict[str, Any]:
    """Known fields only, as {field: {"value", "confidence"}} (no evidence quotes)."""
    out: dict[str, Any] = {}
    for name in StudentProfile.model_fields:
        f: ProfileField[Any] = getattr(profile, name)
        if _known(f):
            dumped = f.model_dump(mode="json", exclude={"evidence"})
            out[name] = {"value": dumped["value"], "confidence": round(f.confidence, 2)}
    return out


def profile_json(profile: StudentProfile) -> str:
    """Deterministic JSON (stable key order) so prompts — and cassette keys — are stable."""
    return json.dumps(compact_profile(profile), sort_keys=True, ensure_ascii=False)


# ------------------------------------------------------------- topic planner
#
# Two checklists (SPEC §8):
#
# * **Readiness** (``StudentProfile.missing_for_recommendation``): home state, income
#   bracket, interests. Gates the "see my matches" button; unchanged here.
# * **Recommendation quality**: before the counselor *offers* matches on its own it must
#   have ASKED (not necessarily got answers to) location preference (distance or
#   regions), campus size/setting, and what matters most (priorities). "Asked" means
#   the planner steered the counselor to that topic on an earlier turn (the persisted
#   ``profile_snapshot.next_topic`` history), so a student who says "no preference" or
#   declines is never asked again. A student who explicitly asks for matches in the
#   CURRENT message skips the checklist for that turn only (no persisted waiver).
#
# Planner keys are NextTopic values plus two internal keys:
#
# * ``location_pref``: the "location" topic asks for the home state until it is known
#   and for distance/regions after that.
# * ``strengths_subjects``: ONE combined question about favorite classes and what the
#   student is good at (covers ``favorite_subjects`` and ``strengths``). Persisted as
#   the NextTopic ``"strengths"`` (no schema change); a stored ``"strengths"`` or legacy
#   ``"favorite_subjects"`` hint both read back as this key, so asking it marks both.

LOCATION_PREF = "location_pref"
STRENGTHS_SUBJECTS = "strengths_subjects"
STRENGTHS_SUBJECTS_FIELDS: tuple[str, ...] = ("favorite_subjects", "strengths")

# Readiness topic -> the missing_for_recommendation() entry it resolves.
READINESS_TOPICS: dict[str, str] = {
    "interests": "interests",
    "location": "home_state",
    "money": "income_bracket",
}
# Recommendation-quality checklist, in the order it is asked.
QUALITY_CHECKLIST: tuple[str, ...] = (LOCATION_PREF, "size_setting", "priorities")
QUALITY_FIELDS: dict[str, tuple[str, ...]] = {
    LOCATION_PREF: ("regions", "max_distance_miles"),
    "size_setting": ("size_pref", "setting_pref"),
    "priorities": ("priorities",),
}
# Core intake, asked before matches are offered: the dream question and interests,
# then favorite classes/strengths and activities (they feed interests -> majors
# matching, so they must come before the offer), home state, money, then the quality
# checklist. Money comes right after home state so readiness completes before the
# checklist: with follow-ups, money last left it around turn 10 (live re-run
# 2026-11-30: 3 of 36 students never became ready in 12 turns). The offer still waits
# for the checklist. Academics (GPA/SAT/ACT, optional) is asked once at the end, right
# before the offer: it drives the Safety/Target/Reach labels, and as a post-offer
# enrichment topic it was asked before the offer in only 2 of 36 sessions (live re-run
# 2026-12-01, GPA/SAT recall 0.23). Skipped if the student already gave a GPA or score.
CORE_ORDER: tuple[str, ...] = (
    "dream_without_money",
    "interests",
    STRENGTHS_SUBJECTS,
    "activities",
    "location",
    "money",
    *QUALITY_CHECKLIST,
    "academics",
)
# Topics skipped only once asked, never because the profile already has the field: one
# activity named in passing (often in a follow-up answer) is not the student's list, and
# skipping the broad question cut activities recall from 0.86 to 0.57 in the live re-run.
ASK_EVEN_IF_KNOWN: frozenset[str] = frozenset({"activities"})
# Follow-ups: after a substantive answer to one of these open topics, the next turn asks
# ONE follow-up about that answer (persisted as the hint "follow_up") before moving on,
# so the conversation digs in instead of marching down the checklist.
FOLLOW_UP: Literal["follow_up"] = "follow_up"
FOLLOW_UP_AFTER: frozenset[str] = frozenset(
    {"dream_without_money", "interests", STRENGTHS_SUBJECTS, "activities"}
)
FOLLOW_UP_MIN_WORDS = 6
# At most this many follow-ups per session: each one delays readiness by a turn (one
# live re-run student had four and was never asked about income).
MAX_FOLLOW_UPS = 2
# Clarify: when the student said two things about the same field that can't both be true
# (the extractor flags it as ``Unclear`` and stores neither), the next turn asks which one
# they meant instead of guessing. Each contradiction is asked about once; at most this
# many per session, so a self-contradicting student can't stall the intake.
CLARIFY: Literal["clarify"] = "clarify"
MAX_CLARIFIES = 2
_NON_ANSWER = re.compile(
    r"\b(i\s+(?:do\s*n['’]?t|dunno)\s+know|not\s+sure|no\s+idea|idk|nothing\s+really|"
    r"no\s+preference|skip|pass)\b",
    re.I,
)


def is_substantive(answer: str | None) -> bool:
    """Worth a follow-up: at least a few words and not a shrug ("I don't know")."""
    if not answer:
        return False
    words = re.findall(r"[A-Za-z0-9'’]+", answer)
    if len(words) < FOLLOW_UP_MIN_WORDS:
        return False
    return not (len(words) < 12 and _NON_ANSWER.search(answer))


# A missing readiness topic is asked at most this many times in all (1 + 2 re-asks).
MAX_READINESS_ASKS = 3
# Enrichment topics: asked once each after matches have been offered.
ENRICH_ORDER: tuple[NextTopic, ...] = ("work_values",)

# Explicit match requests: a NARROW allow-list (SPEC §8). False negatives are cheap (the
# "Show my matches" button is always there); false positives skip the checklist.
# Each pattern must reach the end of its clause, so the noun is the immediate object
# ("show me how to pick schools later" and "which colleges would my brother like" fail).
_TAIL = r"(?:\s+(?:please|now|already|then))*\s*$"
_SHOW_DET = r"(?:(?:my|the|some|a few|any|the list of)\s+)?"
_SHOW_NOUN = r"(?:schools?|colleges?|match(?:es)?|recommendations?|lists?|options?)"
_MATCH_ALLOW = [
    re.compile(p, re.I)
    for p in (
        rf"\bshow me\s+{_SHOW_DET}{_SHOW_NOUN}{_TAIL}",
        rf"\bshow me my options for (?:schools|colleges){_TAIL}",
        rf"\b(?:can|could|may) i (?:see|get|have) (?:my|the) "
        rf"(?:matches|list|recommendations|results){_TAIL}",
        rf"\b(?:what|which) are my (?:matches|recommendations){_TAIL}",
        rf"\b(?:what|which) (?:schools|colleges) (?:would|should|could) "
        rf"(?:fit|suit|work for) me{_TAIL}",
        rf"\b(?:i'?m|i am) ready (?:to see|for) (?:my |the )?"
        rf"(?:matches|schools|colleges|list){_TAIL}",
        rf"\bgive me (?:my|some|a few|the) "
        rf"(?:schools|colleges|matches|recommendations|list){_TAIL}",
        rf"\b(?:can|could) you recommend (?:(?:some|a few) )?(?:schools|colleges){_TAIL}",
    )
]
# Only right after the counselor offered matches: "ok show me", "sure, let's see them".
_AFFIRM = re.compile(
    r"^(?:(?:ok|okay|sure|yes|yeah|yep|yup)\s*)?(?:please\s+)?"
    r"(?:show me|let'?s see(?: them)?|go ahead)(?:\s+(?:please|now))?$",
    re.I,
)
# A clause with a negation or a past-tense/visit verb is never a request.
_MATCH_BLOCK = re.compile(
    r"\b(don'?t|do\s+not|doesn'?t|not|no|never|isn'?t|aren'?t|won'?t|wouldn'?t|"
    r"can'?t|cannot|went|visited|saw|showed|toured|last\s+(week|year|month|time))\b",
    re.I,
)
_CLAUSES = re.compile(r"[.?!;,]+|\bbut\b", re.I)


def _norm_clause(text: str) -> str:
    return " ".join(text.replace("\u2019", "'").split()).strip()


def wants_matches(text: str, *, previous_offer: bool = False) -> bool:
    """True when the CURRENT student message explicitly asks to see their matches.

    Narrow allow-list per clause (``_MATCH_ALLOW``), with no negation or past-tense /
    visit word in the clause. ``previous_offer`` (the counselor's last reply offered
    matches) additionally accepts a bare affirmation: "ok show me", "sure, let's see
    them", "go ahead".
    """
    if previous_offer:
        whole = _norm_clause(re.sub(r"[.?!,;]+", " ", text or ""))
        if _AFFIRM.search(whole):
            return True
    for raw in _CLAUSES.split(text or ""):
        clause = _norm_clause(raw)
        if not clause or _MATCH_BLOCK.search(clause):
            continue
        if any(p.search(clause) for p in _MATCH_ALLOW):
            return True
    return False


def home_state_known(profile: StudentProfile) -> bool:
    """Home state known well enough for readiness (same threshold)."""
    return "home_state" not in profile.missing_for_recommendation()


def topic_key(topic: str | None, home_state_known: bool) -> str | None:
    """Planner key for a persisted hint: "location" asked once the home state was known
    is the location-preference question."""
    if topic == "location" and home_state_known:
        return LOCATION_PREF
    if topic in ("strengths", "favorite_subjects"):
        return STRENGTHS_SUBJECTS
    return topic


class PlannerHistory(NamedTuple):
    """What the planner needs from the persisted hint history."""

    asked: list[str]  # planner keys of earlier hints, oldest first
    offered_after_checklist: bool  # a real (non-waiver) offer was already made


def planner_history(history: Sequence[tuple[StudentProfile, str | None]]) -> PlannerHistory:
    """Planner keys of earlier hints plus whether matches were really offered.

    ``history`` = (profile the hint was planned from, hint) per turn — i.e. each
    snapshot's ``next_topic`` paired with the *previous* snapshot's profile.

    An earlier ``ready_to_recommend`` counts as a real offer only if, AT THE TIME it was
    planned, every quality-checklist item had already been asked or was covered by the
    profile it was planned from. An offer made on a one-turn waiver stays a waiver even
    if the student answers the checklist later, so the normal offer still comes once.
    """
    asked: list[str] = []
    offered = False
    for profile, hint in history:
        key = topic_key(hint, home_state_known(profile))
        if not key:
            continue
        if key == "ready_to_recommend" and not offered:
            missing = profile.missing_for_recommendation()
            prior = set(asked)
            offered = all(q in prior or _covered(profile, q, missing) for q in QUALITY_CHECKLIST)
        asked.append(key)
    return PlannerHistory(asked, offered)


def asked_from_history(history: Sequence[tuple[StudentProfile, str | None]]) -> list[str]:
    """Planner keys of earlier hints, oldest first (see :func:`planner_history`)."""
    return planner_history(history).asked


def _covered(profile: StudentProfile, key: str, missing: list[str]) -> bool:
    if key in READINESS_TOPICS:
        return READINESS_TOPICS[key] not in missing
    if key == STRENGTHS_SUBJECTS:  # combined question: skipped only when both are known
        return all(_known(getattr(profile, f)) for f in STRENGTHS_SUBJECTS_FIELDS)
    fields = QUALITY_FIELDS.get(key) or TOPIC_FIELDS[key]  # type: ignore[index]
    return any(_known(getattr(profile, f)) for f in fields)


def _as_topic(key: str) -> NextTopic:
    """Planner key -> the NextTopic value persisted in ``profile_snapshot.next_topic``."""
    if key == LOCATION_PREF:
        return "location"
    if key == STRENGTHS_SUBJECTS:
        return "strengths"
    return key  # type: ignore[return-value]


def _offered_after_checklist(
    profile: StudentProfile, asked: Sequence[str], missing: list[str]
) -> bool:
    """Fallback when no per-turn profiles are available (``asked`` only): True if some
    earlier ``ready_to_recommend`` had every checklist item asked before it or covered
    by the CURRENT profile. Prefer :func:`planner_history`, which judges each offer
    against the profile it was planned from."""
    for i, key in enumerate(asked):
        if key != "ready_to_recommend":
            continue
        prior = set(asked[:i])
        if all(q in prior or _covered(profile, q, missing) for q in QUALITY_CHECKLIST):
            return True
    return False


def plan_next_topic(
    profile: StudentProfile,
    asked: Sequence[str] = (),
    *,
    student_wants_matches: bool = False,
    offered_after_checklist: bool | None = None,
    last_answer: str | None = None,
    unclear: Sequence[Unclear] = (),
) -> PlannerTopic:
    """The one topic the counselor should raise next (deterministic).

    ``asked`` = planner keys already steered to on earlier turns
    (:func:`asked_from_history`); ``student_wants_matches`` = the latest message asks
    for schools (:func:`wants_matches`); ``offered_after_checklist`` = a real offer was
    already made (:func:`planner_history`; ``None`` falls back to judging from
    ``asked`` and the current profile).

    1. The current message asks for matches: ``ready_to_recommend`` if ready, else the
       first missing readiness topic. This applies to this turn only; nothing persisted
       waives the checklist later.
    2. Core intake in ``CORE_ORDER`` (dream, interests, favorite classes + strengths,
       activities, home state, money, location preference, size/setting, priorities,
       academics); a topic is skipped once asked (a declined or "no preference" answer
       is never re-asked) or once covered by the profile, except topics in
       ``ASK_EVEN_IF_KNOWN`` (activities), which are always asked once.
    3. Readiness still missing after everything was asked once: re-ask the first missing
       readiness topic (not the one asked on the immediately preceding turn), at most
       ``MAX_READINESS_ASKS`` asks per topic in all; past the cap, fall through to
       enrichment. Only when everything is exhausted does the first missing readiness
       topic stay the suggestion.
    4. Ready and matches not yet offered after the checklist: ``ready_to_recommend``.
       An offer made on a one-turn waiver (before the checklist was done) does not
       count, so the normal offer still comes once the checklist completes.
    5. Then enrichment topics once each, and ``ready_to_recommend`` when all are asked.

    Follow-ups (only when ``last_answer``, the student's latest message, is given): if
    the previous hint was an open topic in ``FOLLOW_UP_AFTER`` and the answer is
    substantive (:func:`is_substantive`), this turn is ``follow_up`` — one question
    about that answer, at most ``MAX_FOLLOW_UPS`` per session. Rule 1 still wins, and a
    follow-up never follows a follow-up.

    Clarify (``unclear`` = unresolved contradictions from the latest snapshot): if one
    has not been asked about yet, this turn is ``clarify`` — before follow-ups and the
    intake, after rule 1 — at most ``MAX_CLARIFIES`` per session.
    """
    missing = profile.missing_for_recommendation()
    asked_set = set(asked)
    last = asked[-1] if asked else None
    first_missing = [t for t in READINESS_TOPICS if READINESS_TOPICS[t] in missing]

    if student_wants_matches:
        return "ready_to_recommend" if not missing else first_missing[0]  # type: ignore[return-value]
    if pending_unclear(unclear) is not None and asked.count(CLARIFY) < MAX_CLARIFIES:
        return CLARIFY
    if (
        last in FOLLOW_UP_AFTER
        and asked.count(FOLLOW_UP) < MAX_FOLLOW_UPS
        and is_substantive(last_answer)
    ):
        return FOLLOW_UP

    offered = (
        _offered_after_checklist(profile, asked, missing)
        if offered_after_checklist is None
        else offered_after_checklist
    )
    for key in CORE_ORDER:
        if key in asked_set:
            continue
        if key not in ASK_EVEN_IF_KNOWN and _covered(profile, key, missing):
            continue
        if key == LOCATION_PREF and "home_state" in missing:
            continue  # asked once the home state is known (else it reads as "location")
        return _as_topic(key)

    enrich = [t for t in ENRICH_ORDER if t not in asked_set and not _covered(profile, t, missing)]
    if missing:
        retry = [t for t in first_missing if t != last and asked.count(t) < MAX_READINESS_ASKS]
        if retry:
            return retry[0]  # type: ignore[return-value]
        return enrich[0] if enrich else first_missing[0]  # type: ignore[return-value]
    if not offered:
        return "ready_to_recommend"
    return enrich[0] if enrich else "ready_to_recommend"


TOPIC_GUIDANCE: dict[str, str] = {
    "dream_without_money": "ask the dream question in its exact words",
    "interests": "what they enjoy or might want to study",
    "location": "which state they live in",
    LOCATION_PREF: "how far from home they'd go, or which parts of the country they'd consider",
    "size_setting": "school size and setting (city, suburb, small town or rural)",
    "priorities": "what matters most in a college: cost, career outcomes, prestige, "
    "location or overall fit",
    "money": "roughly which household income range their family is in",
    "academics": "GPA and SAT or ACT, optional",
    "strengths": "what they're good at",
    "favorite_subjects": "their favorite school subjects",
    STRENGTHS_SUBJECTS: "one combined question: which classes they enjoy most and what "
    "they feel they're good at",
    "activities": "clubs, sports, jobs, volunteering or projects; if they already "
    "mentioned one, name it and ask what else they do",
    "work_values": "what they want from work",
    "ready_to_recommend": "offer their college matches",
    CLARIFY: "they said two things that don't fit together; name both kindly and ask which "
    "one they mean. Don't pick one for them",
    FOLLOW_UP: "one follow-up about what they just told you: what draws them to it, a "
    "specific example, or why it matters to them. Don't move to a new topic yet",
}


# What each field is about, for the clarify hint.
UNCLEAR_LABELS: dict[str, str] = {
    "home_state": "which state they live in",
    "income_bracket": "their family's income and what they can pay",
    "budget_cap": "what their family can pay",
    "max_distance_miles": "how far from home they'd go or where",
    "regions": "how far from home they'd go or where",
    "size_pref": "school size",
    "setting_pref": "campus setting",
    "gpa": "their GPA",
    "sat": "their test scores",
    "act": "their test scores",
}


def pending_unclear(unclear: Sequence[Unclear]) -> Unclear | None:
    """The oldest contradiction not yet asked about (what a ``clarify`` turn asks)."""
    return next((u for u in unclear if not u.asked), None)


def merge_unclear(
    previous: Sequence[Unclear],
    new: Sequence[Unclear],
    delta: ProfileDelta | None,
    turn_idx: int,
    *,
    clarified: bool,
    cap_reached: bool = False,
) -> list[Unclear]:
    """Unresolved contradictions after this turn (persisted in the snapshot).

    * An entry asked about on an earlier turn is dropped: the student has answered (or
      let it go), and it is never asked twice.
    * An entry whose field (or any field in its conflict group) got an update this turn
      is resolved and dropped.
    * ``clarified`` = this turn's reply asked the clarify question: the entry it asked
      (:func:`pending_unclear` of ``previous``) is kept, marked asked.
    * New entries are appended with ``turn_idx``; a new entry replaces an older one for
      the same conflict group.
    * ``cap_reached`` = ``MAX_CLARIFIES`` clarify questions have been asked (counting
      this turn): entries not yet asked are dropped, since they never will be.
    """
    target = pending_unclear(previous) if clarified else None
    out: list[Unclear] = []
    for u in previous:
        group = conflict_group(u.field)
        if u.asked or (delta is not None and any(getattr(delta, f, None) for f in group)):
            continue
        out.append(u.model_copy(update={"asked": True}) if u is target else u)
    for n in new:
        out = [u for u in out if u.field not in conflict_group(n.field)]
        out.append(n.model_copy(update={"turn_idx": turn_idx, "asked": False}))
    if cap_reached:
        out = [u for u in out if u.asked]
    return out


ACADEMICS: Final = "academics"
ACADEMIC_LABELS = {"gpa": "GPA", "sat": "SAT", "act": "ACT"}


def academics_status(profile: StudentProfile) -> str:
    """What the profile holds about grades, stated outright so the reply model doesn't
    infer (or invent) that the student already shared them. Live runs showed it
    claiming "you've already told me about grades" when the profile had none."""
    known = [ACADEMIC_LABELS[f] for f in TOPIC_FIELDS[ACADEMICS] if _known(getattr(profile, f))]
    # The note is planned from the profile before the latest message is extracted, so
    # say "on record", not "hasn't shared": the latest message may hold a GPA.
    if not known:
        return "no GPA or test score on record before their latest message"
    # Defensive: the planner only suggests academics when none is known.
    gap = "no test score yet" if "GPA" in known else "no GPA yet"
    return f"on record: {' and '.join(known)}; {gap}"


def describe_topic(
    topic: PlannerTopic, profile: StudentProfile, unclear: Sequence[Unclear] = ()
) -> str:
    """'location (how far from home ...)' — the hint line for the reply prompt. The
    combined classes/strengths topic is named by its planner key; ``clarify`` names the
    two statements."""
    if topic == CLARIFY:
        u = pending_unclear(unclear)
        if u is not None:
            about = UNCLEAR_LABELS.get(u.field, u.field.replace("_", " "))
            other = (
                f'"{u.conflicts_with}"'
                if u.verbatim
                else f'something like "{u.conflicts_with}" (not their exact words)'
            )
            return (
                f'{CLARIFY} (about {about}, they said "{u.quote}" and also {other}; '
                f"{TOPIC_GUIDANCE[CLARIFY]})"
            )
    key = topic_key(topic, home_state_known(profile)) or topic
    name = STRENGTHS_SUBJECTS if key == STRENGTHS_SUBJECTS else topic
    if key == ACADEMICS:
        return f"{name} ({TOPIC_GUIDANCE[key]}; {academics_status(profile)})"
    return f"{name} ({TOPIC_GUIDANCE[key]})"


def render_transcript(turns: list[HistoryTurn]) -> str:
    who = {"user": "student", "assistant": "counselor"}
    return "\n".join(f"{who[t.role]}: {t.text}" for t in turns)
