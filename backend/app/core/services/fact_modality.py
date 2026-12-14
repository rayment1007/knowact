"""Recognize explicit English qualifications around a complete meeting date."""
from __future__ import annotations

import re

from app.core.services.fact_extraction_contract import _DATE_PATTERN, _complete_date


_NEGATIVE = re.compile(
    r"\b(?:not|never|cancelled|canceled|unconfirmed|uncertain|withdrawn)\b"
    r"|\b\w+n['’]t\b|\bno\s+longer\b", re.I)
_TENTATIVE = re.compile(
    r"\b(?:if|unless|assuming|might|may|could|should|would|propos\w*|suggest\w*|consider\w*"
    r"|possibly|tentative\w*|pending|awaiting|whether|tbd)\b"
    r"|\b(?:subject\s+to|dependent\s+on|depending\s+on|contingent\s+on|provided\s+that"
    r"|to\s+be\s+confirmed|as\s+long\s+as)\b", re.I)
_BOUNDARY = re.compile(r"(?<!\d)\.+|\.(?!\d)|[!?;]+|[\r\n\x85\u2028\u2029]+")
_LINE_END = "\r\n\x85\u2028\u2029"
_FOLLOW_UP = re.compile(
    r"^[ \t]*(?:(?:but|however|though|although|and)[, \t]+)?"
    r"(?:it|this|that|the date|pending|subject to|unless|if|only if|tentative|to be confirmed|not yet)\b",
    re.I,
)
_PRIORITY = {"ASSERTION": 0, "PROPOSED_CHANGE": 1, "UNCERTAIN": 2, "QUESTION": 3}


def statement_modality(statement: str) -> str:
    if "?" in statement:
        return "QUESTION"
    # Mask complete date text so May dates cannot look like a modal verb.
    wording = _DATE_PATTERN.sub("<date>", statement)
    if _NEGATIVE.search(wording):
        return "UNCERTAIN"
    if _TENTATIVE.search(wording):
        return "PROPOSED_CHANGE"
    return "ASSERTION"


def evidence_modality(text: str, excerpt: str, value_date: str | None, *,
                      kind: str = "source", fact_type: str = "MEETING_TIME") -> str:
    """Keep qualifiers in any dated statement covered by the exact evidence."""
    if not value_date or not excerpt:
        return statement_modality(excerpt)
    if kind == "calendar" and text.startswith("Event: "):
        # Date attribution independently checks the all-day Starts field.
        # A title can be explicitly tentative, but freeform Description cannot
        # qualify an unrelated date in the structured Starts field.
        return statement_modality(text.splitlines()[0][len("Event: "):])

    strongest = "ASSERTION"
    found = False
    start = 0
    heading = ""
    for boundary in _BOUNDARY.finditer(text + "\n"):
        statement = text[start:boundary.end()]
        for date in _DATE_PATTERN.finditer(statement):
            if _complete_date(date.group()) != value_date:
                continue
            date_start, date_end = start + date.start(), start + date.end()
            # An excerpt position in this window has the entire date inside it.
            earliest = max(0, date_end - len(excerpt))
            if text.find(excerpt, earliest, date_start + len(excerpt)) == -1:
                continue
            found = True
            dated_statement = statement
            if fact_type == "DEADLINE":
                from app.core.services.fact_deadline import deadline_subject

                task = deadline_subject(statement.rstrip().removesuffix(";"))
                if task:
                    # An explicit due statement can name a proposal as the
                    # deliverable. Keep tentative words around that task.
                    neutral_task = re.sub(r"\bproposals?\b", "deliverable", task, flags=re.I)
                    dated_statement = statement.replace(task, neutral_task, 1)
            supporting_text = heading + dated_statement
            # Keep a qualifier explicitly referring back to the date.
            # Independent semicolon clauses have their own modality.
            if boundary.group() == ";":
                following = _BOUNDARY.search(text, boundary.end())
                tail_end = following.end() if following else len(text)
                tail = text[boundary.end():tail_end]
                if _FOLLOW_UP.match(tail):
                    supporting_text += tail
            modality = statement_modality(supporting_text)
            if _PRIORITY[modality] > _PRIORITY[strongest]:
                strongest = modality
            break
        if strongest == "QUESTION":
            return strongest
        # Keep an immediately preceding lead-in such as "Subject to approval:"
        # when the date is on its own line.
        heading = statement if boundary.group()[0] in _LINE_END and statement.rstrip().endswith(":") else ""
        start = boundary.end()
    return strongest if found else statement_modality(excerpt)
