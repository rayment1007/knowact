"""Ground a named assignment in an explicit English source statement."""
from __future__ import annotations

from dataclasses import dataclass
import re

from app.core.services.fact_source_context import evidence_source_context


MAX_RESPONSIBLE_PEOPLE = 8
MAX_RESPONSIBLE_NAME_CHARS = 80
# An Oxford-comma list uses two characters per comma and four for "and ".
MAX_RESPONSIBLE_ORIGINAL_CHARS = MAX_RESPONSIBLE_PEOPLE * MAX_RESPONSIBLE_NAME_CHARS + (
    MAX_RESPONSIBLE_PEOPLE - 1
) * 2 + 4
_SUBJECT = r"(?P<subject>[^,:;?!\r\n]{1,160}?)"
_PEOPLE = rf"(?P<people>.{{2,{MAX_RESPONSIBLE_ORIGINAL_CHARS}}}?)"
_ASSERTIONS = (
    re.compile(rf"{_PEOPLE} (?:has|have) taken over {_SUBJECT} from (?P<old>.+?)", re.I),
    re.compile(rf"for {_SUBJECT},\s*{_PEOPLE} replaces (?P<old>.+?) as owner", re.I),
    re.compile(rf"{_SUBJECT} ownership changed from (?P<old>.+?) to {_PEOPLE}", re.I),
    re.compile(rf"(?:owners?\s+(?:for|of)|assignees?\s+for|"
               rf"responsible(?:\s+(?:person|people|persons))?\s+for)\s+{_SUBJECT}\s*:\s*{_PEOPLE}", re.I),
    re.compile(rf"{_PEOPLE}\s+(?P<verb>(?:is|are)\s+(?:now\s+)?responsible\s+for|owns?)\s+{_SUBJECT}", re.I),
    re.compile(rf"{_SUBJECT}\s+(?:is|are)\s+(?:now\s+)?assigned\s+to\s+{_PEOPLE}", re.I),
)
_BOUNDARIES = re.compile(r"(?<!\d)\.+|\.(?!\d)|[!?;]+|[\r\n\x85\u2028\u2029]+")
_LINE_BREAKS = "\r\n\x85\u2028\u2029"
_LIST_SEPARATOR = re.compile(r"\s*,\s*(?:and\s+)?|\s+and\s+", re.I)
_NAME_WORD = re.compile(r"[^\W\d_]+(?:[-‐‑'’][^\W\d_]+)*")
_NAME_PARTICLES = {"al", "bin", "binti", "da", "de", "del", "della", "di", "du", "la", "van", "von"}
_NON_NAMES = {
    "all", "and", "anyone", "approval", "assigned", "assignee", "backup", "both", "confirmed", "coordinator", "design",
    "developer", "engineering", "everyone", "formerly", "he", "her", "him", "lead", "manager", "me", "nobody",
    "none", "now", "only", "or", "owner", "pending", "people", "previously", "primary", "qa", "reviewer", "she",
    "role", "someone", "staff", "support", "tbd", "team", "temporary", "them", "they", "unassigned", "unknown", "us",
    "we", "you",
}
_INDEFINITE_SCOPE = {
    "deliverable", "entire project", "overall project", "project", "project work", "task", "whole project", "work",
}
_UNSCOPED = re.compile(r"^(?:all|everything|it|my|our|that|them|these|this|those|your)\b", re.I)
_MULTIPLE_SCOPES = re.compile(r"\b(?:and|or|but|whereas|while)\b|[&/]", re.I)
_QUALIFIERS = re.compile(
    r"\b(?:alternative(?:ly)?|backup|draft|formerly|former|historical|interim|old|optional|original|"
    r"outdated|prior|previous(?:ly)?|rescinded|revoked|superseded|temporary|tentative|until|vacant|voided|"
    r"(?:after|awaiting|pending|requires?)\s+approval|once\s+approved|"
    r"approval\s+(?:needed|required)|sign[- ]off\s+(?:needed|required)|step(?:ped|ping|s)?\s+down)\b",
    re.I,
)
_FOLLOW_UP = re.compile(
    r"^\s*(?:(?:but|however|though|although|and)[, \t]+)?"
    r"(?:it|this|that|they|(?:the\s+)?(?:assignment|assignee|owner|ownership)|pending|subject\s+to|unless|if|"
    r"only\s+if|only\s+after|tentative|to\s+be\s+confirmed|not\s+yet|no\s+longer|requires?\s+approval|"
    r"approval\s+(?:needed|required)|draft|once\s+approved|after\s+approval|or|alternatively|rescinded|revoked)\b",
    re.I,
)


@dataclass(frozen=True)
class ResponsiblePersonAssertion:
    subject: str
    value_people: list[str]
    original_value: str
    previous_people: list[str] | None = None


def responsible_person_subject_key(subject: str) -> str:
    """Normalize case, spacing and the leading definite article of a scope."""
    words = subject.casefold().split()
    return " ".join(words[1:] if words[:1] == ["the"] else words)


def normalize_responsible_people(people: list[str] | None) -> list[str] | None:
    """Validate a bounded set of named people and order it independently of evidence wording."""
    if not isinstance(people, list) or not 1 <= len(people) <= MAX_RESPONSIBLE_PEOPLE:
        return None
    names = {}
    for person in people:
        if not isinstance(person, str) or not 2 <= len(person) <= MAX_RESPONSIBLE_NAME_CHARS:
            return None
        words = person.split()
        if not words or len(words) > 6:
            return None
        for index, word in enumerate(words):
            if 0 < index < len(words) - 1 and word in _NAME_PARTICLES:
                continue
            if (not _NAME_WORD.fullmatch(word) or not word[0].isupper()
                    or word.casefold() in _NON_NAMES):
                return None
        name = " ".join(words)
        key = name.casefold()
        if len(name) < 2 or key in names or (len(words) == 1 and len(name) < 4 and name.isupper()):
            return None
        names[key] = name
    return [names[key] for key in sorted(names)]


def _people_from_wording(wording: str) -> list[str] | None:
    if not wording or len(wording) > MAX_RESPONSIBLE_ORIGINAL_CHARS:
        return None
    return normalize_responsible_people(_LIST_SEPARATOR.split(wording.strip()))


def responsible_person_original_value_matches(original_value: str, value_people: list[str] | None) -> bool:
    names = normalize_responsible_people(value_people)
    return names is not None and names == _people_from_wording(original_value)


def responsible_person_excerpt_has_people(excerpt: str, value_people: list[str] | None) -> bool:
    """Check name token presence; source attribution separately checks the complete set."""
    names = normalize_responsible_people(value_people)
    wording = " ".join(excerpt.split())
    return bool(names and all(re.search(r"(?<![\w'’‐‑-])" + re.escape(name) + r"(?![\w'’‐‑-])", wording)
                              for name in names))


def _has_qualifier(text: str) -> bool:
    from app.core.services.fact_modality import statement_modality

    return statement_modality(text) != "ASSERTION" or bool(_QUALIFIERS.search(text))


def parse_responsible_person_statement(statement: str) -> ResponsiblePersonAssertion | None:
    """Recognize a whole direct assignment and every explicitly named joint owner."""
    # Quote prefixes are classified separately against the whole source.
    body = statement.strip().lstrip("> ").rstrip(".!").rstrip()
    if "?" in body or ";" in body:
        return None
    for pattern in _ASSERTIONS:
        match = pattern.fullmatch(body)
        if not match:
            continue
        subject, wording = match["subject"].strip(), match["people"].strip()
        scope = responsible_person_subject_key(subject)
        people = _people_from_wording(wording)
        if (people is None or not re.search(r"\w", scope) or scope in _INDEFINITE_SCOPE
                or _UNSCOPED.search(scope) or _MULTIPLE_SCOPES.search(scope) or _has_qualifier(subject)):
            return None
        verb = match.groupdict().get("verb")
        if verb and (verb.casefold().split()[0] in {"is", "owns"}) != (len(people) == 1):
            return None
        old = match.groupdict().get("old")
        previous = _people_from_wording(old) if old else None
        if old and (previous is None or _has_qualifier(body)):
            return None
        return ResponsiblePersonAssertion(subject, people, wording, previous)
    return None


def responsible_person_attribution_reason(
    text: str, excerpt: str, value_people: list[str] | None, subject: str, *, kind: str = "source",
) -> str | None:
    """Ground the full name set and scope in every occurrence of the exact excerpt."""
    if kind == "calendar":
        return "RESPONSIBLE_PERSON_SOURCE_UNSUPPORTED"
    position = text.find(excerpt) if excerpt else -1
    if position < 0 or not responsible_person_excerpt_has_people(excerpt, value_people):
        return "RESPONSIBLE_PERSON_VALUE_NOT_IN_EVIDENCE"
    if evidence_source_context(text, excerpt) != "DIRECT":
        return "RESPONSIBLE_PERSON_STATEMENT_NOT_SUPPORTED"

    names = normalize_responsible_people(value_people)
    scope = responsible_person_subject_key(subject)
    body = excerpt.strip().rstrip(".!;").rstrip()
    start = 0
    heading = ""
    unmatched = position
    for boundary in _BOUNDARIES.finditer(text + "\n"):
        statement = text[start:boundary.start()]
        complete = text[start:min(len(text), boundary.end())].rstrip(";" + _LINE_BREAKS)
        assertion = parse_responsible_person_statement(complete)
        if 0 <= unmatched < boundary.end():
            if (unmatched < start or unmatched + len(excerpt) > boundary.end() or body != statement.strip()
                    or assertion is None or assertion.value_people != names or _has_qualifier(heading)):
                return "RESPONSIBLE_PERSON_STATEMENT_NOT_SUPPORTED"
            if responsible_person_subject_key(assertion.subject) != scope:
                return "RESPONSIBLE_PERSON_SUBJECT_NOT_SUPPORTED"
            next_statement = boundary.end()
            next_statement += len(text[next_statement:]) - len(text[next_statement:].lstrip())
            following = _BOUNDARIES.search(text, next_statement)
            tail_end = following.end() if following else len(text)
            tail = text[next_statement:tail_end]
            compact_tail = " ".join(tail.split())
            refers_to_names = names is not None and any(
                re.match(re.escape(name) + r"\b", compact_tail, re.I) for name in names
            )
            if (_FOLLOW_UP.match(tail) or refers_to_names) and _has_qualifier(tail):
                return "RESPONSIBLE_PERSON_STATEMENT_NOT_SUPPORTED"
            unmatched = text.find(excerpt, unmatched + 1)
            if 0 <= unmatched < boundary.end():
                return "RESPONSIBLE_PERSON_STATEMENT_NOT_SUPPORTED"
        elif (assertion is not None and responsible_person_subject_key(assertion.subject) == scope
              and assertion.value_people != names and not _has_qualifier(heading)
              and evidence_source_context(text, complete.strip()) == "DIRECT"):
            # Two distinct direct sets for the same scope provide no single current assignment.
            return "RESPONSIBLE_PERSON_STATEMENT_NOT_SUPPORTED"
        if boundary.group()[0] in _LINE_BREAKS:
            if statement.rstrip().endswith(":"):
                heading = statement
            elif len(boundary.group().splitlines()) > 1:
                heading = ""
        start = boundary.end()
    return None if unmatched == -1 else "RESPONSIBLE_PERSON_STATEMENT_NOT_SUPPORTED"
