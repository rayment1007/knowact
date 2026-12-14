"""Provider output for narrative context and independently reviewed project facts.

All fields are required, including explicit nulls. This makes the contract
usable by strict structured-output parsers without default-filled omissions.
Source grounding, date precision and bounded content are service decisions;
schema-conforming AI output alone is never permission to approve a fact.
"""
from __future__ import annotations

from datetime import date
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.services.fact_project_status import StatusValue
from app.core.services.fact_responsible_person import MAX_RESPONSIBLE_NAME_CHARS, MAX_RESPONSIBLE_PEOPLE
from app.core.services.fact_source_context import evidence_source_context


DateFactType = Literal["MEETING_TIME", "DEADLINE"]
ResponsiblePeople = Annotated[
    list[Annotated[str, Field(min_length=2, max_length=MAX_RESPONSIBLE_NAME_CHARS)]],
    Field(min_length=1, max_length=MAX_RESPONSIBLE_PEOPLE),
]


class AtomicDateCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    fact_type: DateFactType
    subject: str
    occurrence: str | None
    value_date: str | None
    original_value: str
    modality: Literal["ASSERTION", "PROPOSED_CHANGE", "QUESTION", "UNCERTAIN"]
    previous_value_date: str | None
    change_cue: str | None
    evidence_text: str
    source_context: Literal["DIRECT", "QUOTED", "FORWARDED", "UNCLEAR"]


class AtomicTimedCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    fact_type: DateFactType
    subject: str
    occurrence: str | None
    value_datetime: str | None
    original_value: str
    modality: Literal["ASSERTION", "PROPOSED_CHANGE", "QUESTION", "UNCERTAIN"]
    previous_value_datetime: str | None
    change_cue: str | None
    evidence_text: str
    source_context: Literal["DIRECT", "QUOTED", "FORWARDED", "UNCLEAR"]


class AtomicStatusCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    fact_type: Literal["PROJECT_STATUS"]
    subject: str
    value_status: StatusValue | None
    original_value: str
    modality: Literal["ASSERTION", "PROPOSED_CHANGE", "QUESTION", "UNCERTAIN"]
    evidence_text: str
    source_context: Literal["DIRECT", "QUOTED", "FORWARDED", "UNCLEAR"]


class AtomicDecisionCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    fact_type: Literal["DECISION"]
    subject: str
    value_choice: str | None
    original_value: str
    modality: Literal["ASSERTION", "PROPOSED_CHANGE", "QUESTION", "UNCERTAIN"]
    evidence_text: str
    source_context: Literal["DIRECT", "QUOTED", "FORWARDED", "UNCLEAR"]


class AtomicResponsiblePersonCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    fact_type: Literal["RESPONSIBLE_PERSON"]
    subject: str
    value_people: ResponsiblePeople | None
    original_value: str
    modality: Literal["ASSERTION", "PROPOSED_CHANGE", "QUESTION", "UNCERTAIN"]
    evidence_text: str
    source_context: Literal["DIRECT", "QUOTED", "FORWARDED", "UNCLEAR"]


class FactBundleOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    summary: str
    key_points: list[str]
    evidence_text: str
    facts: list[
        AtomicDateCandidate | AtomicTimedCandidate | AtomicStatusCandidate
        | AtomicDecisionCandidate | AtomicResponsiblePersonCandidate
    ]


_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")
_MONTH_PATTERN = "(?:" + "|".join(f"{month}(?:)?|{month[:3]}" for month in _MONTHS) + ")"
_DATE_PATTERN = re.compile(
    rf"(?<!\w)(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}\s+{_MONTH_PATTERN}\s+\d{{4}}"
    rf"|{_MONTH_PATTERN}\s+\d{{1,2}},?\s+\d{{4}})(?!\w)", re.I,
)


def _complete_date(text: str) -> str | None:
    """Read only an explicit complete date, never infer a missing year."""
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return date.fromisoformat(text).isoformat()
        parts = text.replace(",", "").split()
        if parts[0].isdigit():
            day, month, year = int(parts[0]), parts[1], int(parts[2])
        else:
            month, day, year = parts[0], int(parts[1]), int(parts[2])
        month_number = next(i for i, name in enumerate(_MONTHS, 1)
                            if month.casefold() in {name.casefold(), name[:3].casefold()})
        return date(year, month_number, day).isoformat()
    except (ValueError, IndexError, StopIteration):
        return None


def mock_fact_bundle(content: str, title: str, context: dict) -> FactBundleOutput:
    """Conservative offline fixture provider; not a semantic-quality baseline.

    It recognizes explicit English assignments, decisions, status statements and complete dates. Missing
    years and invalid dates produce no atomic dates. Quotes and
    proposals remain labelled candidates; they are never promoted to facts.
    """
    from app.core.services.fact_deadline import deadline_previous_date, deadline_subject
    from app.core.services.fact_evidence_attribution import rescheduled_meeting
    from app.core.services.fact_decision import decision_attribution_reason, parse_decision_statement
    from app.core.services.fact_modality import evidence_modality, statement_modality
    from app.core.services.fact_occurrence import assess_occurrence
    from app.core.services.fact_project_status import parse_status_statement, status_attribution_reason
    from app.core.services.fact_responsible_person import (
        parse_responsible_person_statement,
        responsible_person_attribution_reason,
    )

    from app.core.services.fact_timestamps import (
        calendar_start, calendar_timed_assertion, datetime_attribution_reason,
        datetime_occurrence_evidence, parse_timed_assertion,
    )

    passages = [part.strip() for part in re.split(r"(?<=[.!?])\s+|;|\r?\n", content) if part.strip()]
    first = passages[0] if passages else content.strip()
    evidence = first[:1000]
    candidates = []
    supported = context.get("supported_fact_types", (
        "MEETING_TIME", "DEADLINE", "PROJECT_STATUS", "DECISION", "RESPONSIBLE_PERSON",
    ))
    source_kind = context.get("source_kind", "source")
    if source_kind == "calendar":
        if "MEETING_TIME" in supported:
            timed = calendar_timed_assertion(content)
            start = calendar_start(content)
            if timed:
                subject, quote, original, value = timed
                modality = statement_modality(subject) if value else "UNCERTAIN"
                ctx = evidence_source_context(content, quote)
                projected, projected_quote, local_date = datetime_occurrence_evidence(content, quote, value)
                occurrence, _ = assess_occurrence(
                    projected, projected_quote, local_date, subject, None, kind="calendar")
                candidates.append(AtomicTimedCandidate(
                    fact_type="MEETING_TIME", subject=subject, occurrence=occurrence,
                    value_datetime=value, original_value=original, modality=modality,
                    previous_value_datetime=None, change_cue=None, evidence_text=quote, source_context=ctx,
                ))
            elif start:
                subject, field = start
                original = field["value"]
                value_date = _complete_date(original)
                if value_date:
                    quote = content[field.start():field.end("value")]
                    occurrence, _ = assess_occurrence(
                        content, quote, value_date, subject, None, kind="calendar")
                    candidates.append(AtomicDateCandidate(
                        fact_type="MEETING_TIME", subject=subject, occurrence=occurrence,
                        value_date=value_date, original_value=original, modality=statement_modality(subject),
                        previous_value_date=None, change_cue=None, evidence_text=quote,
                        source_context=evidence_source_context(content, quote),
                    ))
        return FactBundleOutput(summary=evidence[:500], key_points=[part[:300] for part in passages[:3]],
            evidence_text=evidence, facts=candidates)

    for passage in passages:
        timed = parse_timed_assertion(passage)
        if timed and timed.fact_type in supported:
            context_kind = evidence_source_context(content, passage)
            modality = statement_modality(passage)
            occurrence = None
            if timed.value_datetime:
                if (modality == "ASSERTION" and context_kind == "DIRECT"
                        and datetime_attribution_reason(content, passage, timed.value_datetime, timed.subject,
                            kind=source_kind, fact_type=timed.fact_type)):
                    modality = "UNCERTAIN"
                if timed.fact_type == "MEETING_TIME":
                    projected, projected_quote, local_date = datetime_occurrence_evidence(
                        content, passage, timed.value_datetime)
                    occurrence, _ = assess_occurrence(projected, projected_quote, local_date, timed.subject, None)
            elif modality == "ASSERTION":
                modality = "UNCERTAIN"
            candidates.append(AtomicTimedCandidate(
                fact_type=timed.fact_type, subject=timed.subject, occurrence=occurrence,
                value_datetime=timed.value_datetime, original_value=timed.original_value, modality=modality,
                previous_value_datetime=timed.previous_value_datetime, change_cue=timed.change_cue,
                evidence_text=passage, source_context=context_kind,
            ))
            if len(candidates) >= 12:
                break
            continue
        assignment = (parse_responsible_person_statement(passage)
                      if "RESPONSIBLE_PERSON" in supported and source_kind != "calendar" else None)
        if assignment:
            source_context = evidence_source_context(content, passage)
            qualified = source_context == "DIRECT" and responsible_person_attribution_reason(
                content, passage, assignment.value_people, assignment.subject, kind=source_kind,
            )
            candidates.append(AtomicResponsiblePersonCandidate(
                fact_type="RESPONSIBLE_PERSON", subject=assignment.subject, value_people=assignment.value_people,
                original_value=assignment.original_value, modality="UNCERTAIN" if qualified else "ASSERTION",
                evidence_text=passage, source_context=source_context,
            ))
            if len(candidates) >= 12:
                break
            continue
        decision = parse_decision_statement(passage) if "DECISION" in supported and source_kind != "calendar" else None
        if decision:
            source_context = evidence_source_context(content, passage)
            qualified = source_context == "DIRECT" and decision_attribution_reason(
                content, passage, decision.value_choice, decision.subject, kind=source_kind)
            candidates.append(AtomicDecisionCandidate(
                fact_type="DECISION", subject=decision.subject, value_choice=decision.value_choice,
                original_value=decision.original_value, modality="UNCERTAIN" if qualified else "ASSERTION",
                evidence_text=passage, source_context=source_context,
            ))
            if len(candidates) >= 12:
                break
            continue
        status = parse_status_statement(passage) if "PROJECT_STATUS" in supported and source_kind != "calendar" else None
        if status:
            source_context = evidence_source_context(content, passage)
            qualified = source_context == "DIRECT" and status_attribution_reason(
                content, passage, status.value_status, status.subject, kind=source_kind)
            candidates.append(AtomicStatusCandidate(
                fact_type="PROJECT_STATUS", subject=status.subject, value_status=status.value_status,
                original_value=status.original_value, modality="UNCERTAIN" if qualified else "ASSERTION",
                evidence_text=passage, source_context=source_context,
            ))
            if len(candidates) >= 12:
                break
            continue
        subject_match = re.search(
            r"\b(?:UAT(?:\s+(?:review|sign-off|testing))?(?:\s+meeting)?"
            r"|(?:(?:project|team|review|planning|kickoff|standup)\s+)?meeting)\b", passage, re.I)
        deadline = deadline_subject(passage) if context.get("source_kind") != "calendar" else None
        scheduled = rescheduled_meeting(passage) if not deadline else None
        if not (deadline or scheduled or subject_match):
            continue
        fact_type = "DEADLINE" if deadline else "MEETING_TIME"
        if fact_type not in supported:
            continue
        subject = deadline or (scheduled["subject"] if scheduled else subject_match.group())
        dates = [(match, _complete_date(match.group())) for match in _DATE_PATTERN.finditer(passage)]
        dates = [(match, parsed) for match, parsed in dates if parsed is not None]
        if not dates:
            continue
        context_kind = evidence_source_context(content, passage)
        cue = re.search(r"\b(?:rescheduled|moved|changed)\s+from\b", passage, re.I)
        replacement = bool(cue and len(dates) == 2 and re.fullmatch(
            r"\s+to\s+", passage[dates[0][0].end():dates[1][0].start()], re.I))
        previous = dates[0][1] if replacement or scheduled else None
        change_cue = scheduled["cue"] if scheduled else cue.group() if replacement else None
        if deadline:
            previous = deadline_previous_date(passage)
            if previous and not change_cue:
                wording = re.search(r"\b(?:extended|replaces|brought forward|pushed back)\b", passage, re.I)
                change_cue = wording.group() if wording else None
        replacement = previous is not None
        chosen = dates[-1] if replacement and dates[0][1] == previous else dates[0]
        value_date = chosen[1] if len(dates) == 1 or replacement else None
        modality = evidence_modality(content, passage, value_date, fact_type=fact_type)
        if not value_date and modality == "ASSERTION":
            modality = "UNCERTAIN"
        occurrence = None
        if fact_type == "MEETING_TIME":
            occurrence, _ = assess_occurrence(content, passage, value_date, subject, None)
        candidates.append(AtomicDateCandidate(
            fact_type=fact_type, subject=subject,
            occurrence=occurrence,
            value_date=value_date,
            original_value=chosen[0].group(), modality=modality,
            previous_value_date=previous, change_cue=change_cue,
            evidence_text=passage, source_context=context_kind,
        ))
        if len(candidates) >= 12:
            break
    return FactBundleOutput(summary=evidence[:500], key_points=[part[:300] for part in passages[:3]],
        evidence_text=evidence, facts=candidates)
