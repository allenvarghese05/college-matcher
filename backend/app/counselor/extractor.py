"""Per-turn profile extractor (Sonnet, structured output).

``schemas.ProfileDelta`` is the internal contract, but its 20 nullable fields exceed the
structured-outputs complexity limits (≤ 24 optional, ≤ 16 union params). The model
therefore fills a flat WIRE schema (:class:`ExtractionWire`): a list of updates, each
naming one field and carrying the value in the typed slot for that field's kind
(``text`` / ``number`` / ``items`` / ``activities``; unused slots hold the sentinels
``""``, ``0``, ``[]``). No optional or nullable params at all. :func:`wire_to_delta`
converts locally, validating every value against ``ProfileDelta`` field by field.

Deterministic guards then drop anything the contract forbids:

* updates whose ``quote`` is not an exact span (word-bounded) of the latest message;
* ``regions`` outside the fixed vocabulary / USPS codes (full state names are mapped);
* ``home_state`` that is not a US state (full names are mapped to USPS codes);
* enum values outside their Literal (after case-insensitive normalisation);
* an update for a field the same extraction flagged as ``unclear`` (a contradiction is
  asked about, never guessed); unclear entries need an exact quote too.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import get_settings
from app.core.llm import Effort, LLMClient
from app.core.logging import Stage, get_logger
from app.counselor.context import (
    REGION_VOCAB,
    HistoryTurn,
    profile_json,
    render_transcript,
    to_usps,
)
from app.counselor.prompts import load_prompt
from app.schemas import (
    LIST_FIELDS,
    Activity,
    Evidence,
    EvidenceSource,
    ExtractionResult,
    NextTopic,
    ProfileDelta,
    StudentProfile,
    Unclear,
    Update,
    conflict_group,
)

log = get_logger(__name__)

# ----------------------------------------------------------------- wire schema

TEXT_FIELDS = ("home_state", "home_zip", "dream_without_money")
ENUM_TEXT_FIELDS = ("income_bracket", "size_pref", "setting_pref")
INT_FIELDS = ("sat", "act", "budget_cap", "max_distance_miles")
FLOAT_FIELDS = ("gpa",)
ITEM_FIELDS = ("interests", "intended_majors", "strengths", "favorite_subjects", "regions")
ENUM_ITEM_FIELDS = ("work_values", "priorities")
ACTIVITY_FIELDS = ("activities",)

WireField = Literal[
    "home_state",
    "home_zip",
    "gpa",
    "sat",
    "act",
    "income_bracket",
    "budget_cap",
    "interests",
    "dream_without_money",
    "intended_majors",
    "strengths",
    "favorite_subjects",
    "activities",
    "work_values",
    "max_distance_miles",
    "regions",
    "size_pref",
    "setting_pref",
    "priorities",
]


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WireActivity(_Wire):
    name: str
    role: str = Field(description='Role if stated, else "".')
    years: float = Field(description="Years if stated, else 0.")
    hours_per_week: float = Field(description="Hours per week if stated, else 0.")


class WireUpdate(_Wire):
    field: WireField
    text: str = Field(
        description="Value for home_state, home_zip, dream_without_money, income_bracket, "
        'size_pref, setting_pref; otherwise "".'
    )
    number: float = Field(
        description="Value for gpa, sat, act, budget_cap, max_distance_miles; otherwise 0."
    )
    items: list[str] = Field(
        description="Values for interests, intended_majors, strengths, favorite_subjects, "
        "regions, work_values, priorities; otherwise []."
    )
    activities: list[WireActivity] = Field(description="Values for activities; otherwise [].")
    confidence: float = Field(description="0 to 1, per the confidence rubric.")
    quote: str = Field(description="Exact words from the latest student message.")


class WireUnclear(_Wire):
    field: WireField
    quote: str = Field(description="Exact words from the latest student message.")
    conflicts_with: str = Field(
        description="The other statement it conflicts with, in the student's words."
    )


class ExtractionWire(_Wire):
    updates: list[WireUpdate]
    unclear: list[WireUnclear]
    next_topic: NextTopic


def _enum_norm(s: str) -> str:
    """Case-insensitive enum normalisation: 'Working Conditions' -> 'working_conditions',
    '48-75K' -> '48-75k', ' Large ' -> 'large'."""
    return re.sub(r"\s+", "_", s.strip().lower())


def _wire_value(u: WireUpdate) -> Any:
    f = u.field
    if f in TEXT_FIELDS:
        return u.text.strip() or None
    if f in ENUM_TEXT_FIELDS:
        return _enum_norm(u.text) or None
    if f in INT_FIELDS:
        return int(round(u.number)) if u.number else None
    if f in FLOAT_FIELDS:
        return u.number if u.number else None
    if f in ITEM_FIELDS:
        return [s.strip() for s in u.items if s.strip()] or None
    if f in ENUM_ITEM_FIELDS:
        return [_enum_norm(s) for s in u.items if s.strip()] or None
    if f in ACTIVITY_FIELDS:
        acts = [
            Activity(
                name=a.name.strip(),
                role=a.role.strip() or None,
                years=a.years or None,
                hours_per_week=a.hours_per_week or None,
            )
            for a in u.activities
            if a.name.strip()
        ]
        return acts or None
    return None  # pragma: no cover - WireField is exhaustive


def _validate_one(name: str, value: Any, confidence: float, quote: str) -> Update[Any] | None:
    payload = {"value": value, "confidence": min(max(confidence, 0.0), 1.0), "quote": quote}
    try:
        upd: Update[Any] | None = getattr(ProfileDelta.model_validate({name: payload}), name)
        return upd
    except ValidationError:
        return None


@dataclass
class WireConversion:
    delta: ProfileDelta
    dropped: list[str]
    # Further surviving quotes for merged list fields (the delta keeps the first one);
    # the orchestrator appends them as evidence so every accepted value is backed.
    extra_quotes: dict[str, list[str]] = field(default_factory=dict)


def wire_to_delta(wire: ExtractionWire, latest: str) -> WireConversion:
    """Convert wire updates to a validated ``ProfileDelta``.

    Every update is checked against the latest message FIRST (its quote must be an
    exact, word-bounded span); only survivors are validated and merged, so an update
    with an invented quote can never ride along with a genuine one. Enum lists keep
    their valid items only. Repeated fields: lists are concatenated (each surviving
    quote is kept as evidence), scalars keep the highest-confidence survivor.
    """
    out: dict[str, Update[Any]] = {}
    extra: dict[str, list[str]] = {}
    dropped: list[str] = []
    for u in wire.updates:
        if not quote_in(u.quote, latest):
            dropped.append(u.field)
            continue
        value = _wire_value(u)
        if value is None:
            dropped.append(u.field)
            continue
        upd = _validate_one(u.field, value, u.confidence, u.quote)
        if upd is None and u.field in ENUM_ITEM_FIELDS:
            valid = [
                v for v in value if _validate_one(u.field, [v], u.confidence, u.quote) is not None
            ]
            upd = _validate_one(u.field, valid, u.confidence, u.quote) if valid else None
        if upd is None:
            dropped.append(u.field)
            continue
        prev = out.get(u.field)
        if prev is not None and u.field in LIST_FIELDS:
            out[u.field] = Update(
                value=list(prev.value) + list(upd.value),
                confidence=max(prev.confidence, upd.confidence),
                quote=prev.quote,
            )
            if upd.quote != prev.quote and upd.quote not in extra.get(u.field, []):
                extra.setdefault(u.field, []).append(upd.quote)
            continue
        if prev is not None and prev.confidence >= upd.confidence:
            continue
        out[u.field] = upd
    return WireConversion(ProfileDelta(**out), dropped, extra)


# ---------------------------------------------------------------------- guards

_DASHES = str.maketrans({"–": "-", "—": "-", "‐": "-", "‑": "-", "’": "'", "‘": "'"})


def _norm(s: str) -> str:
    s = s.translate(_DASHES).replace("“", '"').replace("”", '"').replace("…", "...")
    return re.sub(r"\s+", " ", s).strip().lower()


def quote_in(quote: str, message: str) -> bool:
    """True if ``quote`` is a word-bounded span of ``message`` (after normalisation)."""
    q = _norm(quote).strip(" .,!?;:\"'")
    if not q:
        return False
    return re.search(rf"(?<!\w){re.escape(q)}(?!\w)", _norm(message)) is not None


def build_user_message(profile: StudentProfile, context: list[HistoryTurn], latest: str) -> str:
    return (
        "<current_profile>\n"
        f"{profile_json(profile)}\n"
        "</current_profile>\n\n"
        "<recent_conversation>\n"
        f"{render_transcript(context) or '(start of conversation)'}\n"
        "</recent_conversation>\n\n"
        "<latest_student_message>\n"
        f"{latest}\n"
        "</latest_student_message>\n\n"
        "Extract only what the latest student message states, then choose next_topic."
    )


def sanitize(delta: ProfileDelta, latest: str) -> tuple[ProfileDelta, list[str]]:
    """Return a cleaned delta and the names of dropped fields (for metrics/logs)."""
    data = delta.model_copy(deep=True)
    dropped: list[str] = []
    for name in ProfileDelta.model_fields:
        upd: Update[Any] | None = getattr(data, name)
        if upd is None:
            continue
        if name == "riasec" or not quote_in(upd.quote, latest):
            setattr(data, name, None)
            dropped.append(name)
            continue
        if name == "regions":
            kept: list[str] = []
            for r in upd.value:
                low = r.strip().lower().replace(" ", "_").replace("-", "_")
                code = to_usps(r)
                if low in REGION_VOCAB:
                    kept.append(low)
                elif code is not None:
                    kept.append(code)
            if kept:
                upd.value = list(dict.fromkeys(kept))
            else:
                setattr(data, name, None)
                dropped.append(name)
        elif name == "home_state":
            code = to_usps(upd.value)
            if code is not None:
                upd.value = code
            else:
                setattr(data, name, None)
                dropped.append(name)
    return data, dropped


def wire_unclear(
    wire: ExtractionWire, latest: str, earlier_student: Sequence[str] = ()
) -> list[Unclear]:
    """Unclear entries whose quote is an exact span of the latest message, one per
    conflict group. ``verbatim`` records whether ``conflicts_with`` is also the
    student's exact words (in the latest message or an earlier student turn)."""
    out: dict[frozenset[str], Unclear] = {}
    for u in wire.unclear:
        other = u.conflicts_with.strip()
        group = conflict_group(u.field)
        if not other or not quote_in(u.quote, latest) or group in out:
            continue
        verbatim = any(quote_in(other, t) for t in (latest, *earlier_student))
        out[group] = Unclear(
            field=u.field, quote=u.quote.strip(), conflicts_with=other, verbatim=verbatim
        )
    return list(out.values())


def drop_unclear_fields(
    delta: ProfileDelta, unclear: list[Unclear]
) -> tuple[ProfileDelta, list[str]]:
    """Remove updates for every field in a flagged entry's conflict group."""
    covered = {f for u in unclear for f in conflict_group(u.field)}
    flagged = [f for f in ProfileDelta.model_fields if f in covered and getattr(delta, f)]
    if not flagged:
        return delta, []
    return delta.model_copy(update=dict.fromkeys(flagged)), flagged


@dataclass
class ExtractionOutcome:
    result: ExtractionResult
    extra_quotes: dict[str, list[str]] = field(default_factory=dict)


def add_extra_evidence(
    profile: StudentProfile,
    extra_quotes: dict[str, list[str]],
    turn_idx: int,
    source: EvidenceSource,
) -> StudentProfile:
    """Append one Evidence per extra quote (after ``apply_delta``); returns a copy."""
    if not extra_quotes:
        return profile
    out = profile.model_copy(deep=True)
    for name, quotes in extra_quotes.items():
        pf = getattr(out, name)
        for q in quotes:
            pf.evidence.append(Evidence(quote=q, turn_idx=turn_idx, source=source))
    return out


@dataclass
class Extractor:
    llm: LLMClient
    model: str = field(default_factory=lambda: get_settings().MODEL_FAST)
    effort: Effort = "medium"
    max_tokens: int = 16000
    context_turns: int = 6

    async def extract(
        self,
        history: list[HistoryTurn],
        latest: str,
        profile: StudentProfile,
        *,
        stage: Stage | None = None,
    ) -> ExtractionResult:
        """``history`` = turns before the latest student message (oldest first)."""
        return (await self.extract_with_evidence(history, latest, profile, stage=stage)).result

    async def extract_with_evidence(
        self,
        history: list[HistoryTurn],
        latest: str,
        profile: StudentProfile,
        *,
        stage: Stage | None = None,
    ) -> ExtractionOutcome:
        """Like :meth:`extract`, plus extra evidence quotes for merged list fields."""
        context = history[-self.context_turns :]
        prompt = load_prompt("extractor")
        wire = await self.llm.parse(
            self.model,
            prompt.text,
            [{"role": "user", "content": build_user_message(profile, context, latest)}],
            ExtractionWire,
            effort=self.effort,
            max_tokens=self.max_tokens,
            stage=stage,
        )
        conv = wire_to_delta(wire, latest)
        delta, dropped = sanitize(conv.delta, latest)
        earlier = [t.text for t in history if t.role == "user"]
        unclear = wire_unclear(wire, latest, earlier)
        delta, flagged = drop_unclear_fields(delta, unclear)
        dropped = conv.dropped + dropped
        extra = {k: v for k, v in conv.extra_quotes.items() if getattr(delta, k) is not None}
        if stage is not None:
            stage.set(
                prompt=prompt.id,
                dropped_fields=dropped,
                next_topic=wire.next_topic,
                unclear=[u.field for u in unclear],
            )
        if dropped:
            log.info("extract_dropped_fields", fields=dropped)
        if flagged:
            log.info("extract_unclear_dropped", fields=flagged)
        result = ExtractionResult(delta=delta, next_topic=wire.next_topic, unclear=unclear)
        return ExtractionOutcome(result, extra)
