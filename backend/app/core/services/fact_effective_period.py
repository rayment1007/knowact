"""Evidence-backed applicability for accepted facts. All stored bounds use UTC."""
from bisect import bisect_right
from datetime import datetime, timezone
import re

from sqlalchemy import and_, case

from app.core.fact_models import FactVersion
from app.core.services.fact_timestamps import calendar_start, canonical_datetime


_CUE = re.compile(
    r"\b(?:effective|until|(?:takes?|taking|took|come[s]?\s+into|go(?:es)?\s+into)\s+effect"
    r"|(?:starting|beginning)\s+(?:from|on|after|tomorrow|today|next|\d{4})"
    r"|valid\s+(?:from|on|after|through|to)|appl(?:y|ies)\s+(?:from|after|through)|as\s+of|in\s+effect"
    r"|expires?\s+(?:on|at|after|tomorrow|today|next|\d{4}))\b", re.I)
_HEADING = re.compile(
    r"(?:effective|valid)\s+from\s+(?P<start>\S+?)"
    r"(?:\s+until\s+(?P<end>\S+?))?\s*:\s*$", re.I)
_FOLLOW_UP = re.compile(
    r"^(?:effective|valid|until|starting|beginning|as\s+of|in\s+effect|appl(?:y|ies)|expires?"
    r"|(?:this|that|these|those|it|they|the\s+(?:above|change|decision|policy|restriction|status|update))\b)", re.I)
_TRAILING_PERIOD = re.compile(
    r"(?:this (?:change|decision|policy|restriction|status|update)|it) "
    r"(?:is (?:effective|valid) from|takes effect (?:from|on|at)) (?P<start>\S+?)"
    r"(?: until (?P<end>\S+?))?\.?$", re.I)
MESSAGES = {
    "EFFECTIVE_TIME_UNSUPPORTED": "Select evidence with an explicit effective period and time zone.",
    "EFFECTIVE_PERIOD_CHANGED": "Edit the candidate to capture the effective period in its evidence.",
    "NOT_YET_EFFECTIVE": "This change becomes effective later. Compare it again when its period starts.",
    "EFFECTIVE_PERIOD_EXPIRED": "This statement's effective period has ended.",
}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _bounds(match):
    if not match:
        return None
    start = canonical_datetime(match["start"])
    end = canonical_datetime(match["end"])
    if not start or (match["end"] and (not end or end <= start)):
        return None
    return {"effective_from": start, **({"effective_until": end} if end else {})}


def source_bounds(text, excerpt, *, kind=None):
    """Resolve an explicit heading or a directly referring trailing qualifier.

    A qualifier inside the assertion or an ambiguous extent needs clarification.
    A repeated passage cannot be used to drop a qualifier at another location.
    """
    if not excerpt or not _CUE.search(text):
        return {}
    if kind == "calendar" and (event := calendar_start(text)):
        # The event's title and structured Starts field support its schedule.
        # A policy or deadline in the free-form description has a separate scope.
        title, starts = event
        start = text.find(excerpt)
        if 0 <= start <= starts.start("value") and starts.end("value") <= start + len(excerpt):
            return None if _CUE.search(title) else {}
    positions, periods = [], []
    position = 0
    active = {}
    awaiting_assertion = False
    paragraph_start = None
    previous_statements = None
    for line in text.splitlines(keepends=True):
        content = line.strip()
        positions.append(position)
        position += len(line)
        line_period = None
        if not content:
            paragraph_start = None
            if not awaiting_assertion:
                active = {}
        elif _CUE.search(content):
            if content.endswith(":"):
                bounds = _bounds(_HEADING.fullmatch(content))
                active = None if awaiting_assertion and active != bounds else bounds
                awaiting_assertion = True
                paragraph_start = previous_statements = None
            else:
                # A trailing qualifier can be on its own line, including a
                # separate paragraph explicitly referring back to the claim.
                bounds = _bounds(_TRAILING_PERIOD.fullmatch(content))
                if previous_statements and _FOLLOW_UP.match(content):
                    for prior in previous_statements:
                        periods[prior] = bounds if periods[prior] in ({}, bounds) else None
                    line_period = bounds
                else:
                    previous_statements = None
                active = None
                awaiting_assertion = False
                paragraph_start = None
        else:
            awaiting_assertion = False
            if paragraph_start is None:
                paragraph_start = len(positions) - 1
            previous_statements = range(paragraph_start, len(positions))
        periods.append(line_period or active)

    found = None
    offset = 0
    while (start := text.find(excerpt, offset)) >= 0:
        offset = start + 1
        first = bisect_right(positions, start) - 1
        last = bisect_right(positions, start + len(excerpt) - 1) - 1
        for index in range(first, last + 1):
            bounds = periods[index]
            if bounds is None or (found is not None and found != bounds):
                return None
            found = bounds
    return found


def period_problem(text, excerpt, value, *, kind=None):
    bounds = source_bounds(text, excerpt, kind=kind)
    if bounds is None:
        return "EFFECTIVE_TIME_UNSUPPORTED"
    if bounds != {k: value[k] for k in ("effective_from", "effective_until") if k in value}:
        return "EFFECTIVE_PERIOD_CHANGED"
    return window_problem(bounds)


def window_problem(value):
    now = utc_now()
    if value.get("effective_from", "") > now:
        return "NOT_YET_EFFECTIVE"
    if "effective_until" in value and now >= value["effective_until"]:
        return "EFFECTIVE_PERIOD_EXPIRED"
    return None


def display_status(version):
    end = (version.value_json or {}).get("effective_until")
    if version.status == "CURRENT" and end and end <= utc_now():
        return "EXPIRED"
    return version.status


def version_status_sql():
    end = FactVersion.value_json["effective_until"].as_string()
    return case((and_(FactVersion.status == "CURRENT", end <= utc_now()), "EXPIRED"),
                else_=FactVersion.status)
