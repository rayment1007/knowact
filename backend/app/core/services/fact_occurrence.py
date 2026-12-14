"""Validate a suggested meeting iteration against the dated source statement."""
from __future__ import annotations

import re

from app.core.services.fact_extraction_contract import _DATE_PATTERN, _complete_date


_LABEL = re.compile(
    r"(?<!\w)(?P<kind>release|round|sprint|iteration|phase|session|week|cycle)"
    r"(?:[ \t_\-]+|[ \t]*#[ \t]*)(?P<id>"
    r"[0-9]{4}[ \t_-]+(?:Q[1-4]|W(?:0[1-9]|[1-4][0-9]|5[0-3]))\b"
    r"|Q[1-4][ \t_-]+[0-9]{4}\b|[a-z0-9]+(?:[.\-][a-z0-9]+)*)(?!\w)", re.I)
_REPEATS = re.compile(r"\b(?:daily|weekly|monthly|quarterly|recurring|every|each)\b", re.I)
_SENTENCE_BREAK = re.compile(r"[!?;\r\n\u2028\u2029]|(?<!\d)\.|\.(?!\d)")
_CONJUNCTION = re.compile(r"\b(?:and|but|while|whereas|versus)\b", re.I)
_CONNECTOR = re.compile(r"[\s,():–—\-]*(?:(?:for|of|the|weekly|monthly|daily|recurring)\b[\s,():–—\-]*)*", re.I)
_NOISE = {"", "on", "is", "was", "to", "from", "rescheduled", "rescheduled from", "rescheduled to",
          "scheduled", "moved", "changed", "the", "at", "for", "review", "meeting", "release", "round",
          "sprint", "weekly", "daily", "monthly", "recurring", "next", "this", "each", "every",
          "next week", "this week", "last week"}


def _key(text):
    return " ".join(re.sub(r"[-_#]+", " ", text.casefold()).split())


def _labels(statement):
    dates = [value.span() for value in _DATE_PATTERN.finditer(statement)]
    for match in _LABEL.finditer(statement):
        identifier = match["id"]
        if any(start <= match.start("id") < end for start, end in dates):
            continue
        # Keep explicit numbered IDs and familiar named editions. A capital
        # letter in ordinary prose does not identify an occurrence by itself.
        if (_key(identifier) not in _NOISE and
                (any(char.isdigit() for char in identifier)
                 or identifier.casefold() in {"alpha", "beta", "gamma", "one", "two", "three"})):
            yield match


def _anchors(statement, subject_pattern):
    subjects = list(subject_pattern.finditer(statement))
    marks = list(_labels(statement))
    if len({_key(mark.group()) for mark in marks}) > 1:
        return None, True
    for mark in marks:
        for subject in subjects:
            if mark.end() <= subject.start():
                join = statement[mark.end():subject.start()]
            elif mark.start() >= subject.end():
                join = statement[subject.end():mark.start()]
            else:
                join = ""  # The extracted subject itself includes the label.
            if _CONNECTOR.fullmatch(join):
                return mark.group(), False
    return None, bool(marks)


def _local_occurrence(text, excerpt, value_date, subject, kind):
    """Return (source label, repeated, ambiguous) for subject/date evidence."""
    tokens = re.findall(r"[^\W_]+", subject or "")
    if not tokens or not value_date or not excerpt or excerpt not in text:
        return None, False, False
    subject_pattern = re.compile(r"(?<!\w)" + r"[\s_\-]+".join(map(re.escape, tokens)) + r"(?!\w)", re.I)
    if kind == "calendar" and text.startswith("Event: "):
        title = text.splitlines()[0][len("Event: "):]
        # The existing date attribution guard independently verifies that the
        # excerpt covers Starts. Description and Ends cannot supply an identity.
        label, ambiguous = _anchors(title, subject_pattern)
        return label, bool(_REPEATS.search(title)), ambiguous

    anchors = {}
    recurring = ambiguous = False
    start = 0
    for boundary in _SENTENCE_BREAK.finditer(text + "\n"):
        statement = text[start:boundary.start()]
        sentence_start, start = start, boundary.end()
        if not subject_pattern.search(statement):
            continue
        for date in _DATE_PATTERN.finditer(statement):
            if _complete_date(date.group()) != value_date:
                continue
            # This date must fall inside an exact occurrence of the evidence.
            left = max(0, sentence_start + date.end() - len(excerpt))
            right = sentence_start + date.start() + len(excerpt)
            if text.find(excerpt, left, right) < 0:
                continue
            part_start = max((m.end() for m in _CONJUNCTION.finditer(statement, 0, date.start())), default=0)
            after = _CONJUNCTION.search(statement, date.end())
            clause = statement[part_start:after.start() if after else len(statement)]
            if not subject_pattern.search(clause):
                if list(_labels(statement)) or _REPEATS.search(statement):
                    ambiguous = True
                continue
            label, multiple = _anchors(clause, subject_pattern)
            anchors[_key(label or "")] = label
            recurring |= bool(_REPEATS.search(clause))
            ambiguous |= multiple
    return next(iter(anchors.values()), None), recurring, ambiguous or len(anchors) > 1


def assess_occurrence(text, excerpt, value_date, subject, hint, *, kind="source", calendar_occurrence=None):
    label, recurring, ambiguous = _local_occurrence(text, excerpt, value_date, subject, kind)
    if ambiguous:
        return None, "OCCURRENCE_AMBIGUOUS"
    if kind == "calendar" and calendar_occurrence:
        return calendar_occurrence, None
    key = _key(hint or "")
    if hint and _DATE_PATTERN.fullmatch(hint.strip()):
        key = ""
    if key not in _NOISE and key != _key(label or ""):
        return None, "OCCURRENCE_NOT_GROUNDED"
    if recurring and not label:
        return None, "OCCURRENCE_REQUIRED"
    return label, None


def occurrence_review_reason(text, excerpt, value_date, subject, selected_occurrence, *,
                             kind="source", identity_name="", calendar_occurrence=None):
    label, recurring, ambiguous = _local_occurrence(text, excerpt, value_date, subject, kind)
    if ambiguous:
        return "OCCURRENCE_AMBIGUOUS"
    chosen = _key(selected_occurrence or "")
    if kind == "calendar" and calendar_occurrence:
        return None if chosen == _key(calendar_occurrence) else "OCCURRENCE_NOT_GROUNDED"
    if re.fullmatch(r"calendar instance [0-9a-f]{32}", chosen):
        return "OCCURRENCE_NOT_GROUNDED"
    if chosen and (chosen in _NOISE or _DATE_PATTERN.fullmatch(selected_occurrence.strip())):
        return "OCCURRENCE_NOT_GROUNDED"
    named = {_key(m.group()) for m in _labels(identity_name)}
    if label:
        expected = _key(label)
        if (chosen and chosen != expected) or (named and named != {expected}):
            return "OCCURRENCE_NOT_GROUNDED"
        if not chosen and expected not in named:
            return "OCCURRENCE_REQUIRED"
    elif recurring:
        # A recurring statement must identify a session in the evidence.
        # A free-text key supplies a name but cannot supply that evidence.
        return "OCCURRENCE_REQUIRED"
    return None
