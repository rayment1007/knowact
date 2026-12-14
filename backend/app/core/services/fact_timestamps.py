"""Evidence checks for explicitly zoned meeting times and deadlines."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re

from app.core.services.fact_deadline import _COORDINATED, _REPLACEMENT, _SINGLE_DATE, _subject_key
from app.core.services.fact_extraction_contract import _DATE_PATTERN, _complete_date
from app.core.services.fact_modality import statement_modality
from app.core.services.fact_occurrence import _key as occurrence_key, _labels as occurrence_labels
from app.core.services.fact_source_context import evidence_source_context


_ISO_DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_OFFSET = r"[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]"
_ISO_CLOCK = r"(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?"
_ISO_VALUE = re.compile(rf"{_ISO_DATE}T{_ISO_CLOCK}(?:Z|{_OFFSET})", re.I)
_ISO_TEXT = rf"{_ISO_DATE}T{_ISO_CLOCK}(?:Z|{_OFFSET})?"
_CLOCK = r"(?:[0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?(?:[ \t]*[ap]m)?|[0-9]{1,2}[ \t]*[ap]m|noon|midnight)"
_NARRATIVE_CLOCK = re.compile(
    rf"(?P<clock>{_CLOCK})(?:[ \t]*(?P<zone>UTC(?:{_OFFSET})?|Z|{_OFFSET}))?", re.I)
_STAMP = re.compile(
    rf"(?<![\w.+-])(?:{_ISO_TEXT}|{_DATE_PATTERN.pattern}[ \t]*(?:,?[ \t]*at[ \t]+|,[ \t]*|[ \t]+)"
    rf"{_NARRATIVE_CLOCK.pattern})(?![\w:+-]|\.[0-9])", re.I)
_CLOCK_HINT = re.compile(
    r"(?:[0-9]{1,2}:[0-9]{2}|\b[0-9]{1,2}\s*[ap]m\b|\b(?:noon|midnight)\b|"
    rf"{_ISO_DATE}T[0-9])", re.I)
_LOCAL_ISO = re.compile(rf"(?P<date>{_ISO_DATE})[T ](?P<clock>{_ISO_CLOCK})(?P<zone>Z|{_OFFSET})?", re.I)
_SEPARATORS = re.compile(r"(?<!\d)\.+|\.(?!\d)|[!?;]+|[\r\n\x85\u2028\u2029]+")
_HEADING_BREAKS = "\r\n\x85\u2028\u2029"
_ISO_T = re.compile(rf"(?<={_ISO_DATE})T(?=[0-9]{{2}}:)", re.I)
_CALENDAR_END = re.compile(r"(?m)^Starts: (?P<value>[^\r\n]+)\r?\nEnds: [^\r\n]*\Z")
_SUBJECT = r"(?P<subject>[^,:;!?]{1,160}?)"
_MEETING = (
    re.compile(rf"{_SUBJECT}\s+(?:(?:is|was)\s+(?:scheduled\s+)?)?(?:on|at|for)", re.I),
    re.compile(rf"{_SUBJECT}\s+(?:starts?|begins?)(?:\s+(?:on|at))?", re.I),
    re.compile(rf"{_SUBJECT}\s*:", re.I),
)
_MOVE = re.compile(rf"{_SUBJECT}\s+(?:(?:was|has been)\s+)?(?:moved|rescheduled|changed)\s+from", re.I)
_CHANGE_CUE = re.compile(r"\b(?:moved|rescheduled|changed)\s+from\b", re.I)
_MEETING_NAME = re.compile(r"\b(?:meeting|review|standup|kickoff|uat|check-in|call|demo|sync)\b", re.I)
_FOLLOW_UP = re.compile(
    r"^\s*(?:(?:but|however|though|although|and)[, \t]+)?(?:it|this|that|"
    r"(?:the\s+)?(?:meeting|deadline|time|schedule)|pending|subject\s+to|unless|if|only\s+if|"
    r"tentative|to\s+be\s+confirmed|not\s+yet|cancelled|canceled|no\s+longer)\b", re.I)
_HISTORICAL_HEADING = re.compile(
    r"\b(?:former|historical|old|original|outdated|previous|prior|superseded)\s+"
    r"(?:(?:deadline|event|meeting)\s+)?(?:agenda|dates?|plan|schedule|times?)\b", re.I)
_CLOCK_FOLLOW_UP = re.compile(r"^\s*(?:(?:deadline|meeting|start)\s+)?time\s*:", re.I)
_NONSPACE = re.compile(r"\S")


@dataclass(frozen=True)
class TimedAssertion:
    fact_type: str
    subject: str
    value_datetime: str | None
    previous_value_datetime: str | None
    original_value: str
    change_cue: str | None
    start: int
    end: int


def canonical_datetime(value: str | None) -> str | None:
    """Convert an explicit ISO offset to UTC. Never infer an offset."""
    if not isinstance(value, str) or not _ISO_VALUE.fullmatch(value) or value.endswith("-00:00"):
        return None
    try:
        instant = datetime.fromisoformat(value.upper().replace("Z", "+00:00"))
        return instant.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    except (ValueError, OverflowError):
        return None


def _read_stamp(raw: str) -> tuple[str | None, str | None]:
    """Return canonical UTC and the source's own calendar date."""
    iso = _LOCAL_ISO.fullmatch(raw)
    if iso:
        value = canonical_datetime(f"{iso['date']}T{iso['clock']}{iso['zone'] or ''}")
        return value, _complete_date(iso["date"])
    day = _DATE_PATTERN.match(raw)
    if not day:
        return None, None
    local_date = _complete_date(day.group())
    wording = re.sub(r"^\s*(?:,\s*)?(?:at\s+)?", "", raw[day.end():], flags=re.I)
    clock = _NARRATIVE_CLOCK.fullmatch(wording)
    if not local_date or not clock or not clock["zone"]:
        return None, local_date
    parts = re.fullmatch(r"(?P<hour>[0-9]{1,2})(?::(?P<minute>[0-9]{2})(?::(?P<second>[0-9]{2}))?)?"
                         r"\s*(?P<meridiem>[ap]m)?", clock["clock"], re.I)
    if not parts:
        return None, local_date
    hour = int(parts["hour"])
    if parts["meridiem"]:
        if not 1 <= hour <= 12:
            return None, local_date
        hour = hour % 12 + (12 if parts["meridiem"].casefold() == "pm" else 0)
    zone = clock["zone"].upper().removeprefix("UTC") or "Z"
    value = f"{local_date}T{hour:02d}:{parts['minute'] or '00'}:{parts['second'] or '00'}{zone}"
    return canonical_datetime(value), local_date


def datetime_original_value_matches(original: str, value_datetime: str) -> bool:
    value = canonical_datetime(value_datetime)
    return bool(value and _STAMP.fullmatch(original) and _read_stamp(original)[0] == value)


def timestamp_in_excerpt(excerpt: str, value_datetime: str) -> bool:
    return datetime_evidence_date(excerpt, value_datetime) is not None


def datetime_evidence_date(excerpt: str, value_datetime: str | None) -> str | None:
    """Read the date in the actual written offset, including UTC midnight crossings."""
    target = canonical_datetime(value_datetime)
    if target is None:
        return None
    dates = {local for match in _STAMP.finditer(excerpt)
             for val, local in [_read_stamp(match.group())] if val == target}
    return next(iter(dates)) if len(dates) == 1 else None


def datetime_occurrence_evidence(text: str, excerpt: str, value_datetime: str | None):
    """Pass local dates to existing label checks without altering source offsets."""
    local_date = datetime_evidence_date(excerpt, value_datetime)
    return _ISO_T.sub(" ", text), _ISO_T.sub(" ", excerpt), local_date


def _named_subject(prefix, replacement):
    patterns = (("DEADLINE", _REPLACEMENT if replacement else _SINGLE_DATE),
                ("MEETING_TIME", (_MOVE,) if replacement else _MEETING))
    for fact_type, options in patterns:
        for option in options:
            if (match := option.fullmatch(prefix)) is None:
                continue
            subject = match["subject"].strip()
            if (not _subject_key(subject) or _COORDINATED.search(subject)
                    or _CLOCK_HINT.search(subject)):
                continue
            if fact_type == "MEETING_TIME" and not _MEETING_NAME.search(subject):
                continue
            return fact_type, subject
    return None


def parse_timed_assertion(statement: str) -> TimedAssertion | None:
    """Read an explicit single scope and instant, or a literal from/to change."""
    stamps = list(_STAMP.finditer(statement))
    if len(stamps) not in (1, 2):
        return None
    old, current = stamps[0], stamps[-1]
    if statement[current.end():].strip().rstrip(".!?").strip():
        return None
    prefix = statement[:old.start()].strip().lstrip("> ").strip()
    replacement = len(stamps) == 2
    if replacement and not re.fullmatch(r"\s+to\s+", statement[old.end():current.start()], re.I):
        return None
    named = _named_subject(prefix, replacement)
    if named is None:
        return None
    fact_type, subject = named
    value = _read_stamp(current.group())[0]
    previous = _read_stamp(old.group())[0] if replacement else None
    if replacement and (not previous or previous == value):
        value = None
    cue = _CHANGE_CUE.search(prefix) if replacement else None
    return TimedAssertion(fact_type, subject, value, previous if value else None,
                          current.group(), cue.group() if cue else None, current.start(), current.end())


def datetime_change_matches(excerpt: str, previous: str | None, current: str | None) -> bool:
    proposal = canonical_datetime(current)
    old = canonical_datetime(previous)
    return bool(old and proposal and any(
        assertion.previous_value_datetime == old and assertion.value_datetime == proposal
        for start, end, _, _ in _statements(excerpt)
        if (assertion := parse_timed_assertion(excerpt[start:end])) is not None))


def _statements(text):
    start = 0
    heading = ""
    for stop in _SEPARATORS.finditer(text + "\n"):
        yield start, min(stop.start(), len(text)), heading, stop
        wording = text[start:stop.start()].rstrip()
        if stop.group()[0] in _HEADING_BREAKS:
            if wording.endswith(":"):
                heading = wording
            elif len(stop.group().splitlines()) > 1:
                heading = ""
        start = stop.end()


def _covers(text, excerpt, start, end):
    """Check every exact occurrence can supply a span through its source line."""
    return text.find(excerpt, max(0, end - len(excerpt)), start + len(excerpt)) >= 0


def calendar_start(text: str):
    """Read the final structured Starts line, after any free-form fields."""
    if not text.startswith("Event: ") or not (match := _CALENDAR_END.search(text)):
        return None
    return text.splitlines()[0][len("Event: "):], match


def calendar_timed_assertion(text: str):
    start = calendar_start(text)
    if start is None:
        return None
    subject, match = start
    raw = match["value"]
    if not _CLOCK_HINT.search(raw):
        return None
    quote = text[match.start():match.end("value")]
    return subject, quote, raw, canonical_datetime(raw)


def _meeting_scope(subject):
    marks = list(occurrence_labels(subject))
    if len(marks) != 1:
        return _subject_key(subject), None
    mark = marks[0]
    before = subject[:mark.start()].rstrip(" (:[-–—")
    after = subject[mark.end():].lstrip(" ):]-–—")
    if before and after:
        return _subject_key(subject), None
    before = re.sub(r"\b(?:for|of)\s*$", "", before, flags=re.I)
    return _subject_key(before or after), occurrence_key(mark.group())


def _same_subject(actual, expected, fact_type):
    if _subject_key(actual) and _subject_key(actual) == _subject_key(expected):
        return True
    if fact_type == "MEETING_TIME":
        actual_base, actual_label = _meeting_scope(actual)
        expected_base, expected_label = _meeting_scope(expected)
        return bool(actual_label and actual_base and actual_base == expected_base
                    and (not expected_label or actual_label == expected_label))
    return False


def _different_occurrence(first, second):
    if first.fact_type != "MEETING_TIME":
        return False
    _, first_label = _meeting_scope(first.subject)
    _, second_label = _meeting_scope(second.subject)
    return bool(first_label and second_label and first_label != second_label)


def _following_statement(text, boundary):
    if not (first := _NONSPACE.search(text, boundary.end())):
        return ""
    start = first.start()
    end = _SEPARATORS.search(text, start)
    return text[start:end.start() if end else len(text)]


def date_has_clock(text: str, excerpt: str, value_date: str, *, kind: str) -> bool:
    """Prevent a dated clock claim from being accepted after its time was dropped."""
    if kind == "calendar":
        start = calendar_start(text)
        return bool(start and _CLOCK_HINT.search(start[1]["value"]))
    for start, end, _, boundary in _statements(text):
        statement = text[start:end]
        following = _following_statement(text, boundary)
        if not (_CLOCK_HINT.search(statement)
                or (_CLOCK_FOLLOW_UP.match(following) and _CLOCK_HINT.search(following))):
            continue
        projected = _ISO_T.sub(" ", statement)
        if any(_complete_date(match.group()) == value_date
                and _covers(text, excerpt, start + match.start(), start + match.end())
                for match in _DATE_PATTERN.finditer(projected)):
            return True
    return False


def datetime_attribution_reason(
    text: str, excerpt: str, value_datetime: str, subject: str, *, kind: str, fact_type: str,
) -> str | None:
    """Check exact timestamp, scope, modality and positive source context together."""
    value = canonical_datetime(value_datetime)
    if not excerpt or excerpt not in text or not value or not timestamp_in_excerpt(excerpt, value):
        return "DATETIME_NOT_IN_EVIDENCE"
    if evidence_source_context(text, excerpt) != "DIRECT":
        return "DATETIME_STATEMENT_NOT_SUPPORTED"
    if kind == "calendar":
        if fact_type != "MEETING_TIME":
            return "DATETIME_SOURCE_UNSUPPORTED"
        start = calendar_start(text)
        if not start:
            return "DATETIME_STATEMENT_NOT_SUPPORTED"
        title, field = start
        if not _same_subject(title, subject, fact_type):
            return "DATETIME_SUBJECT_NOT_SUPPORTED"
        if statement_modality(title) != "ASSERTION":
            return "DATETIME_NON_ASSERTIVE"
        if (canonical_datetime(field["value"]) != value
                or not _covers(text, excerpt, field.start("value"), field.end("value"))
                or excerpt in text[:field.start()]):
            return "DATETIME_STATEMENT_NOT_SUPPORTED"
        return None

    accepted = []
    comparable = []
    for start, end, heading, boundary in _statements(text):
        statement = text[start:end]
        nearby = [stamp for stamp in _STAMP.finditer(statement) if _read_stamp(stamp.group())[0] == value
                  and _covers(text, excerpt, start + stamp.start(), start + stamp.end())]
        assertion = parse_timed_assertion(statement)
        in_scope = bool(assertion and assertion.fact_type == fact_type
                        and _same_subject(assertion.subject, subject, fact_type))
        if not nearby and not in_scope:
            continue
        following = _following_statement(text, boundary)
        supports = heading + " " + statement + boundary.group()
        if _FOLLOW_UP.match(following):
            supports += " " + following
        qualified = statement_modality(supports) != "ASSERTION" or bool(_HISTORICAL_HEADING.search(heading))
        if nearby:
            if qualified:
                return "DATETIME_NON_ASSERTIVE"
            if (not assertion or assertion.fact_type != fact_type or assertion.value_datetime != value
                    or any((assertion.start, assertion.end) != stamp.span() for stamp in nearby)):
                return "DATETIME_STATEMENT_NOT_SUPPORTED"
            if not in_scope:
                return "DATETIME_SUBJECT_NOT_SUPPORTED"
            accepted.append((assertion, start))
        elif (not qualified and assertion and assertion.value_datetime and assertion.value_datetime != value
                and evidence_source_context(text, statement.strip()) == "DIRECT"):
            comparable.append((assertion, start))
    if not accepted:
        return "DATETIME_NOT_IN_EVIDENCE"
    for chosen, chosen_position in accepted:
        for other, other_position in comparable:
            if _different_occurrence(chosen, other):
                continue
            if other_position < chosen_position and other.value_datetime == chosen.previous_value_datetime:
                continue  # An explicit newer from/to claim supersedes this matching written value.
            return "DATETIME_STATEMENT_NOT_SUPPORTED"
    return None
