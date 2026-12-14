"""Ground explicit, named decisions in their complete source statements."""
from __future__ import annotations

from dataclasses import dataclass
import re

from app.core.services.fact_source_context import evidence_source_context


MAX_DECISION_CHARS = 240
_TOPIC = r"(?P<subject>[^,:;?!\r\n]{1,160}?)"
_CHOICE = rf"(?P<choice>.{{1,{MAX_DECISION_CHARS}}})"
# Restrict explicit transitions to unambiguous named choices.
_OPTION = r"[\w-]+(?:[ \t]+[\w-]+){0,7}"
_ASSERTIONS = (
    re.compile(rf"{_TOPIC}\s+decision (?:(?:was|has been) )?(?:changed|revised) from (?P<old>{_OPTION}) to (?P<choice>{_OPTION})", re.I),
    re.compile(rf"for {_TOPIC},\s*(?:we|the team) rescinded the earlier choice of (?P<old>{_OPTION}) and approved (?P<choice>{_OPTION})", re.I),
    re.compile(rf"for {_TOPIC},\s*(?:we|the team) replaced (?P<old>{_OPTION}) with (?P<choice>{_OPTION})", re.I),
    re.compile(rf"(?:final\s+|approved\s+)?decision\s+(?:for|on|about)\s+{_TOPIC}\s*:\s*{_CHOICE}", re.I),
    re.compile(rf"for\s+{_TOPIC}\s*,\s*(?:we|the\s+team)\s+decided\s+to\s+{_CHOICE}", re.I),
)
_BOUNDARIES = re.compile(r"(?<!\d)\.+|\.(?!\d)|[!?;]+|[\r\n\x85\u2028\u2029]+")
_LINE_BREAKS = "\r\n\x85\u2028\u2029"
_GENERIC_TOPICS = {
    "decision", "project", "whole project", "entire project", "overall project",
    "topic", "issue", "work", "plan", "option", "options", "it",
}
_UNSCOPED = re.compile(r"^(?:this|that|these|those|it|them|all|everything)\b", re.I)
_MULTIPLE_TOPICS = re.compile(r"\b(?:and|or|versus|vs)\b|[&/]", re.I)
_ALTERNATIVES = re.compile(r"\b(?:or|either|versus|vs|alternatively)\b|\s+/\s+", re.I)
_QUALIFIERS = re.compile(
    r"\b(?:draft|preliminary|recommend(?:s|ed|ation)?|after\s+approval|once\s+approved|"
    r"requires?\s+approval|approval\s+(?:needed|required)|sign[- ]off\s+(?:needed|required)|"
    r"for\s+discussion|discussion\s+only|later\s+decision|rescinded|revoked|superseded)\b",
    re.I,
)
_HISTORIC_HEADING = re.compile(r"\b(?:former|historical|previous|original|old|superseded)\b", re.I)
_FOLLOW_UP = re.compile(
    r"^[ \t]*(?:(?:but|however|though|although|and)[, \t]+)?"
    r"(?:it|this|that|the\s+decision|pending|subject\s+to|unless|if|only\s+if|only\s+after|"
    r"tentative|to\s+be\s+confirmed|not\s+yet|requires?\s+approval|approval\s+(?:needed|required)|"
    r"draft|preliminary|once\s+approved|after\s+approval|or|alternatively|rescinded|revoked|superseded)\b",
    re.I,
)


@dataclass(frozen=True)
class DecisionAssertion:
    subject: str
    value_choice: str
    original_value: str
    previous_choice: str | None = None


def decision_subject_key(subject: str) -> str:
    """Normalize case and spacing without changing a topic's punctuation."""
    words = subject.casefold().split()
    if words[:1] == ["the"]:
        words = words[1:]
    return " ".join(words)


def normalize_decision_choice(choice: str) -> str:
    """Collapse whitespace while preserving the phrasing and case of a choice."""
    return " ".join(choice.split()) if isinstance(choice, str) else ""


def decision_excerpt_has_choice(excerpt: str, value_choice: str) -> bool:
    choice = normalize_decision_choice(value_choice)
    return bool(choice and len(choice) <= MAX_DECISION_CHARS and re.search(
        r"(?<!\w)" + re.escape(choice) + r"(?!\w)", normalize_decision_choice(excerpt)))


def _has_qualifier(text: str) -> bool:
    from app.core.services.fact_modality import statement_modality

    return statement_modality(text) != "ASSERTION" or bool(_QUALIFIERS.search(text))


def parse_decision_statement(statement: str) -> DecisionAssertion | None:
    """Recognize one explicit choice for one named decision topic."""
    body = statement.strip().lstrip("> ").rstrip(".!").rstrip()
    if not body or "?" in body or ";" in body:
        return None
    for pattern in _ASSERTIONS:
        match = pattern.fullmatch(body)
        if not match:
            continue
        subject, wording = match["subject"].strip(), match["choice"].strip()
        scope = decision_subject_key(subject)
        value = normalize_decision_choice(wording)
        if (not re.search(r"\w", scope) or scope in _GENERIC_TOPICS
                or _UNSCOPED.search(scope) or _MULTIPLE_TOPICS.search(subject)
                or not re.search(r"\w", value) or _ALTERNATIVES.search(value)
                or value.casefold() in {"later", "none", "unknown", "undecided", "no decision"}
                or _has_qualifier(subject) or _has_qualifier(value)):
            return None
        old = match.groupdict().get("old")
        if old and (_has_qualifier(old) or _ALTERNATIVES.search(old)
                    or re.search(r"\b(?:and|to|with|but)\b", old + " " + value, re.I)):
            return None
        return DecisionAssertion(subject, value, wording, normalize_decision_choice(old) if old else None)
    return None


def decision_attribution_reason(
    text: str, excerpt: str, value_choice: str, subject: str, *, kind: str = "source",
) -> str | None:
    """Require every location of the exact evidence to assert the same choice."""
    if kind == "calendar":
        return "DECISION_SOURCE_UNSUPPORTED"
    position = text.find(excerpt) if excerpt else -1
    if position < 0 or not decision_excerpt_has_choice(excerpt, value_choice):
        return "DECISION_CHOICE_NOT_IN_EVIDENCE"
    if evidence_source_context(text, excerpt) != "DIRECT":
        return "DECISION_STATEMENT_NOT_SUPPORTED"
    body = excerpt.strip().rstrip(".!;").rstrip()
    start = 0
    heading = ""
    for boundary in _BOUNDARIES.finditer(text + "\n"):
        statement = text[start:boundary.start()]
        if position < boundary.end():
            assertion = parse_decision_statement(statement + boundary.group().rstrip(";"))
            if (position < start or position + len(excerpt) > boundary.end() or body != statement.strip()
                    or assertion is None or assertion.value_choice != normalize_decision_choice(value_choice)
                    or _has_qualifier(heading) or _HISTORIC_HEADING.search(heading)):
                return "DECISION_STATEMENT_NOT_SUPPORTED"
            if decision_subject_key(assertion.subject) != decision_subject_key(subject):
                return "DECISION_SUBJECT_NOT_SUPPORTED"
            if boundary.group() in {";", "."}:
                following = _BOUNDARIES.search(text, boundary.end())
                tail_end = following.end() if following else len(text)
                tail = text[boundary.end():tail_end]
                if _FOLLOW_UP.match(tail) and (_has_qualifier(tail) or _ALTERNATIVES.search(tail)):
                    return "DECISION_STATEMENT_NOT_SUPPORTED"
            position = text.find(excerpt, position + 1)
            if position == -1:
                return None
            if position < boundary.end():
                return "DECISION_STATEMENT_NOT_SUPPORTED"
        heading = statement if boundary.group()[0] in _LINE_BREAKS and statement.rstrip().endswith(":") else ""
        start = boundary.end()
    return "DECISION_STATEMENT_NOT_SUPPORTED"
