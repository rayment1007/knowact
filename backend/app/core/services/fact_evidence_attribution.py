"""Conservative local attribution for the M1 complete-date contract.

This is a structural guard, not semantic entailment or identity matching.
It prevents a date in another sentence/clause from borrowing the extracted
subject, including when a reviewer trims the evidence down to the bare date.
Unsupported multi-date clauses stay uncertain rather than guessing a pairing.
"""
from __future__ import annotations

import re

from app.core.services.fact_deadline import deadline_attribution_reason, is_explicit_deadline_evidence
from app.core.services.fact_extraction_contract import _DATE_PATTERN, _complete_date


def rescheduled_meeting(statement: str):
    """Match a single named meeting with explicit former and revised dates."""
    date = _DATE_PATTERN.pattern
    match = re.fullmatch(
        rf"(?:the )?(?P<subject>[\w'’ -]{{1,130}}?\b(?:meeting|inspection|briefing|workshop|review))"
        rf"(?:\s+\([\w -]{{1,40}}\))?\s+(?:formerly|previously) (?:set|scheduled) for "
        rf"(?P<old>{date}) (?:is now|has been|was) (?P<cue>moved|rescheduled) to (?P<new>{date})",
        statement.strip().rstrip(".!"), re.I,
    )
    if match and not re.search(r"\b(?:and|or|but|while|whereas|deadline|said|reported|denied)\b", match["subject"], re.I):
        if _complete_date(match["old"]) and _complete_date(match["new"]):
            return match
    return None


def _words(value: str) -> str:
    # Internal legacy canonical keys may use hyphens/underscores. This is only
    # punctuation/spacing normalization, not a reviewed semantic alias.
    return " ".join(re.findall(r"\w+", value.casefold().replace("_", " ")))


def _has_subject(clause: str, subject: str) -> bool:
    return bool(subject and re.search(r"(?<!\w)" + re.escape(_words(subject)) + r"(?!\w)", _words(clause)))


def date_attribution_reason(text: str, excerpt: str, value_date: str, subject: str,
                            *, kind: str = "source") -> str | None:
    """Return a clarification code when local subject/date support is absent.

    Only values occurring inside the exact excerpt count. Their surrounding
    source clause is inspected even if the excerpt hides its subject/wording.
    A single explicit from/to replacement is the supported multi-date case.
    """
    start = text.find(excerpt)
    if start < 0 or not excerpt or not _words(subject):
        return "DATE_ATTRIBUTION_UNCLEAR"
    end = start + len(excerpt)

    # Calendar fields are a structured adapter contract, not adjacent prose.
    # Do not let a description date or the exclusive Ends date stand in for
    # this event's all-day Starts value.
    if kind == "calendar":
        from app.core.services.fact_timestamps import calendar_start

        structured = calendar_start(text)
        if structured is not None:
            title, begins = structured
            if (begins["value"] == value_date and _has_subject(title, subject)
                    and start <= begins.start("value") and begins.end("value") <= end):
                return None
        return "DATE_ATTRIBUTION_UNCLEAR"

    found_value = False
    ambiguous_dates = False
    for clause_match in re.finditer(r"[^.!?;\r\n]+", text):
        if clause_match.start() >= end:
            break
        if clause_match.end() <= start:
            continue
        clause = clause_match.group()
        dates = [(match, _complete_date(match.group())) for match in _DATE_PATTERN.finditer(clause)]
        dates = [(match, value) for match, value in dates if value is not None]
        selected = [match for match, value in dates if value == value_date
                    and start <= clause_match.start() + match.start()
                    and clause_match.start() + match.end() <= end]
        if not selected:
            continue
        found_value = True
        if not _has_subject(clause, subject):
            continue
        if len({value for _, value in dates}) == 1:
            return None
        # Preserve a direct, single-subject "moved from old to new" statement;
        # the old-side date is not the asserted replacement value.
        if len(dates) == 2:
            (old_match, _), (new_match, new_value) = dates
            scheduled = rescheduled_meeting(clause)
            if (scheduled and _words(scheduled["subject"]) == _words(subject).removeprefix("the ")
                    and new_value == value_date):
                return None
            prefix = clause[:old_match.start()]
            cue = re.search(r"\b(?:rescheduled|moved|changed)\s+from\s*$", prefix, re.I)
            # A coordinated subject is not a single-subject replacement in
            # this bounded contract. Do not guess which meeting was moved.
            subject_prefix = _words(prefix[:cue.start()]) if cue else ""
            remainder = re.sub(r"(?<!\w)" + re.escape(_words(subject)) + r"(?!\w)",
                " ", subject_prefix, count=1)
            coordinated = re.search(r"\b(?:and|while|whereas|but|versus)\b", remainder)
            if (cue and _has_subject(prefix[:cue.start()], subject)
                    and not coordinated
                    and re.fullmatch(r"\s+to\s+", clause[old_match.end():new_match.start()], re.I)
                    and new_value == value_date):
                return None
        ambiguous_dates = True
    if ambiguous_dates:
        return "AMBIGUOUS_SUBJECT_DATE_PAIRING"
    return "SUBJECT_DATE_NOT_LOCALLY_SUPPORTED" if found_value else "DATE_ATTRIBUTION_UNCLEAR"


def date_fact_attribution_reason(text: str, excerpt: str, value_date: str, subject: str,
                                 *, kind: str, fact_type: str) -> str | None:
    if fact_type == "DEADLINE":
        return deadline_attribution_reason(text, excerpt, value_date, subject, kind=kind)
    if fact_type != "MEETING_TIME":
        return "UNSUPPORTED_DATE_FACT_TYPE"
    if is_explicit_deadline_evidence(text, excerpt, value_date, kind=kind):
        return "DATE_FACT_TYPE_MISMATCH"
    return date_attribution_reason(text, excerpt, value_date, subject, kind=kind)
