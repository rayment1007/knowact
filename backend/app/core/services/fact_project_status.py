"""Ground direct, named project-status statements in their exact source wording."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal

from app.core.services.fact_source_context import evidence_source_context


StatusValue = Literal["NOT_STARTED", "IN_PROGRESS", "BLOCKED", "COMPLETED"]

_STATE_BY_WORDING: dict[str, StatusValue] = {
    "not started": "NOT_STARTED",
    "in progress": "IN_PROGRESS",
    "blocked": "BLOCKED",
    "complete": "COMPLETED",
    "completed": "COMPLETED",
}
_STATE = r"not\s+started|in\s+progress|blocked|completed?"
_VALUE_WORDING = re.compile(rf"(?<!\w)(?:{_STATE})(?!\w)", re.I)
_ASSERTION = re.compile(
    rf"(?P<subject>[\w][\w \t'’\-\u2010\u2011]{{0,159}}?)\s+"
    rf"(?:(?:is|are|remains)\s+(?:now\s+|still\s+)?(?P<state>{_STATE})"
    r"|(?:has|have)\s+(?:been\s+(?P<done>completed)|(?P<not_started>not\s+started))"
    rf"|(?:changed|moved)\s+from\s+(?P<previous>{_STATE})\s+to\s+(?P<current>{_STATE}))",
    re.I,
)
_BOUNDARIES = re.compile(r"(?<!\d)\.+|\.(?!\d)|[!?;]+|[\r\n\x85\u2028\u2029]+")
_LINE_BREAKS = "\r\n\x85\u2028\u2029"
_INDEFINITE_SCOPE = {"project", "overall project", "whole project", "entire project", "project status",
                     "project work", "work", "status", "it", "task", "phase", "milestone", "deliverable", "integration"}
_NON_SUBJECT = re.compile(
    r"^(?:i|you|we|he|she|they|this|that|these|those|everything|nothing|all|our|my|your)\b"
    r"|\b(?:and|or|but|plus|while|whereas|said|says|reported|claims|claimed|believes|believed"
    r"|thinks|thought|looks|seems|appears|expected|that)\b",
    re.I,
)
_FOLLOW_UP = re.compile(
    r"^[ \t]*(?:(?:but|however|though|although|and)[, \t]+)?"
    r"(?:it|this|that|the status|pending|subject to|unless|if|only if|tentative|to be confirmed|not yet)\b",
    re.I,
)


@dataclass(frozen=True)
class StatusAssertion:
    subject: str
    value_status: StatusValue
    original_value: str
    previous_status: StatusValue | None = None


def status_subject_key(text: str) -> str:
    """Normalize a status scope for both identity storage and evidence matching."""
    words = re.findall(r"[^\W_]+", text.casefold())
    if words[:1] == ["the"]:
        words = words[1:]
    return " ".join(words)


def _wording_key(text: str) -> str:
    return " ".join(text.casefold().split())


def status_original_value_matches(original_value: str, value_status: str) -> bool:
    value = _STATE_BY_WORDING.get(_wording_key(original_value))
    return value is not None and value == value_status


def status_excerpt_has_value(excerpt: str, value_status: str) -> bool:
    return any(status_original_value_matches(match.group(), value_status)
               for match in _VALUE_WORDING.finditer(excerpt))


def parse_status_statement(statement: str) -> StatusAssertion | None:
    """Recognize whole English assertions with a single explicit scope."""
    from app.core.services.fact_modality import statement_modality

    if "?" in statement:
        return None
    # The context check separately classifies the leading email quote marker.
    body = statement.strip().lstrip("> ").rstrip(".!").rstrip()
    active = re.fullmatch(
        rf"(?:we|the team) (?:changed|moved) (.+?) status from ({_STATE}) to ({_STATE})",
        body, re.I,
    )
    if active:
        body = f"{active[1]} changed from {active[2]} to {active[3]}"
    match = _ASSERTION.fullmatch(body)
    if not match:
        return None
    subject = match["subject"]
    scope = status_subject_key(subject)
    if (not scope or scope in _INDEFINITE_SCOPE or _NON_SUBJECT.search(scope)
            or statement_modality(subject) != "ASSERTION"):
        return None
    previous = _STATE_BY_WORDING[_wording_key(match["previous"])] if match["previous"] else None
    original_value = match["current"] or match["state"] or match["done"] or match["not_started"]
    return StatusAssertion(subject, _STATE_BY_WORDING[_wording_key(original_value)], original_value, previous)


def status_attribution_reason(
    text: str, excerpt: str, value_status: str, subject: str, *, kind: str = "source",
) -> str | None:
    """Require every occurrence of the passage to assert this state for this scope."""
    from app.core.services.fact_modality import statement_modality

    if kind == "calendar":
        return "STATUS_SOURCE_UNSUPPORTED"
    position = text.find(excerpt) if excerpt else -1
    if position < 0 or not status_excerpt_has_value(excerpt, value_status):
        return "STATUS_VALUE_NOT_IN_EVIDENCE"
    if evidence_source_context(text, excerpt) != "DIRECT":
        return "STATUS_STATEMENT_NOT_SUPPORTED"

    body = excerpt.strip().rstrip(".!;").rstrip()
    start = 0
    heading = ""
    for boundary in _BOUNDARIES.finditer(text + "\n"):
        statement = text[start:boundary.start()]
        if position < boundary.end():
            assertion = parse_status_statement(statement + boundary.group().rstrip(";"))
            # Matching only the trailing status phrase loses the scope.
            if (position < start or position + len(excerpt) > boundary.end() or body != statement.strip()
                    or assertion is None or assertion.value_status != value_status
                    or statement_modality(heading) != "ASSERTION"):
                return "STATUS_STATEMENT_NOT_SUPPORTED"
            if status_subject_key(assertion.subject) != status_subject_key(subject):
                return "STATUS_SUBJECT_NOT_SUPPORTED"
            if boundary.group() == ";":
                following = _BOUNDARIES.search(text, boundary.end())
                tail_end = following.end() if following else len(text)
                tail = text[boundary.end():tail_end]
                if _FOLLOW_UP.match(tail) and statement_modality(tail) != "ASSERTION":
                    return "STATUS_STATEMENT_NOT_SUPPORTED"
            position = text.find(excerpt, position + 1)
            if position == -1:
                return None
            # An overlapping second match in the same clause is ambiguous.
            if position < boundary.end():
                return "STATUS_STATEMENT_NOT_SUPPORTED"
        heading = statement if boundary.group()[0] in _LINE_BREAKS and statement.rstrip().endswith(":") else ""
        start = boundary.end()
    return "STATUS_STATEMENT_NOT_SUPPORTED"
