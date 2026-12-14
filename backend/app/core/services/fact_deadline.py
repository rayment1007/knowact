"""Ground complete-date Deadline facts in explicit single-task statements."""
from __future__ import annotations

from dataclasses import dataclass
import re

from app.core.services.fact_extraction_contract import _DATE_PATTERN, _complete_date


_BOUNDARY = re.compile(r"(?<!\d)\.+|\.(?!\d)|[!?;]+|[\r\n\x85\u2028\u2029]+")
_TASK = r"(?P<subject>[^,:;!?]{1,160}?)"
_SINGLE_DATE = (
    re.compile(rf"(?:the\s+)?deadline\s+for\s+{_TASK}\s*(?::|\s+is(?:\s+due)?(?:\s+(?:on|by))?)", re.I),
    re.compile(rf"{_TASK}\s+deadline\s*(?::|\s+is(?:\s+(?:on|by))?)", re.I),
    re.compile(rf"{_TASK}\s+(?:is|are)\s+due(?:\s+(?:on|by))?", re.I),
)
_REPLACEMENT = (
    re.compile(rf"(?:we|the team) extended (?:the )?{_TASK} deadline from", re.I),
    re.compile(rf"(?:the\s+)?deadline\s+for\s+{_TASK}\s+(?:(?:was|has been)\s+)?"
        r"(?:moved|changed|rescheduled|brought forward|pushed back)\s+from", re.I),
    re.compile(rf"{_TASK}\s+deadline\s+(?:(?:was|has been)\s+)?(?:moved|changed|rescheduled|brought forward|pushed back)\s+from", re.I),
)
_COORDINATED = re.compile(r"\b(?:and|or|plus|but|while|whereas|versus)\b|[&/]", re.I)


@dataclass(frozen=True)
class _Deadline:
    subject: str
    value: str
    date_start: int
    date_end: int
    previous_date: str | None


def _subject_key(text: str) -> tuple[str, ...]:
    words = tuple(re.findall(r"[^\W_]+", text.casefold()))
    return words[1:] if words[:1] == ("the",) else words


def _deadline(statement: str) -> _Deadline | None:
    dates = list(_DATE_PATTERN.finditer(statement))
    if len(dates) not in (1, 2):
        return None
    values = [_complete_date(date.group()) for date in dates]
    if any(value is None for value in values):
        return None
    date = dates[-1]
    value = values[-1]
    if value is None or statement[date.end():].strip().rstrip(".!?").strip():
        return None  # Includes clock times, offsets and alternative dates.
    prefix = statement[:dates[0].start()].strip().lstrip("> ").strip()
    patterns = _SINGLE_DATE
    previous = None
    if len(dates) == 2:
        previous = values[0]
        between = statement[dates[0].end():date.start()]
        if previous == value:
            return None
        if re.fullmatch(r"\s+replaces the (?:previous|former|original) (?:submission )?deadline of\s+", between, re.I):
            patterns = (re.compile(rf"for {_TASK},", re.I),)
            date, value, previous = dates[0], previous, value
        elif re.fullmatch(r"\s+to\s+", between, re.I):
            patterns = _REPLACEMENT
            if ((prefix.casefold().endswith("brought forward from") and value >= previous)
                    or (prefix.casefold().endswith("pushed back from") and value <= previous)):
                return None
        else:
            return None
    for pattern in patterns:
        match = pattern.fullmatch(prefix)
        if match is None:
            continue
        subject = match.group("subject").strip()
        if not _subject_key(subject) or _COORDINATED.search(subject):
            return None
        return _Deadline(subject, value, date.start(), date.end(), previous)
    return None


def deadline_previous_date(statement: str) -> str | None:
    deadline = _deadline(statement)
    return deadline.previous_date if deadline else None


def deadline_subject(statement: str) -> str | None:
    """Find the task for a supported deadline in one source statement."""
    deadline = _deadline(statement)
    return deadline.subject if deadline else None


def _dated_statements(text: str, excerpt: str, value_date: str):
    """Yield statements with the complete selected date inside an exact quote."""
    if not excerpt or excerpt not in text:
        return
    start = 0
    for boundary in _BOUNDARY.finditer(text + "\n"):
        statement = text[start:boundary.start()]
        for date in _DATE_PATTERN.finditer(statement):
            if _complete_date(date.group()) != value_date:
                continue
            date_start, date_end = start + date.start(), start + date.end()
            # The quote's start must be at or before this date and its end must
            # reach the end of the date. Check every exact occurrence.
            earliest_quote_start = max(0, date_end - len(excerpt))
            if text.find(excerpt, earliest_quote_start, date_start + len(excerpt)) != -1:
                yield statement, date.start(), date.end()
        start = boundary.end()


def is_explicit_deadline_evidence(
    text: str, excerpt: str, value_date: str, *, kind: str = "source",
) -> bool:
    """Identify deadline wording even when labelled as a meeting by a provider."""
    if kind == "calendar":
        return False
    for statement, _start, _end in _dated_statements(text, excerpt, value_date):
        if _deadline(statement) is not None:
            return True
    return False


def deadline_attribution_reason(
    text: str, excerpt: str, value_date: str, subject: str, *, kind: str = "source",
) -> str | None:
    """Require every location of the exact dated excerpt to support this task."""
    if kind == "calendar":
        return "DEADLINE_SOURCE_UNSUPPORTED"
    expected = _subject_key(subject)
    if not expected:
        return "DEADLINE_SUBJECT_NOT_SUPPORTED"

    matched = False
    for statement, date_start, date_end in _dated_statements(text, excerpt, value_date):
        deadline = _deadline(statement)
        if (deadline is None or deadline.value != value_date
                or (deadline.date_start, deadline.date_end) != (date_start, date_end)):
            return "DEADLINE_STATEMENT_NOT_SUPPORTED"
        if _subject_key(deadline.subject) != expected:
            return "DEADLINE_SUBJECT_NOT_SUPPORTED"
        matched = True
    return None if matched else "DEADLINE_DATE_NOT_IN_EVIDENCE"
