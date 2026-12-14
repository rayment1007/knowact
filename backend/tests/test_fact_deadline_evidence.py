import pytest

from app.core.services.fact_deadline import (
    deadline_attribution_reason,
    deadline_subject,
    is_explicit_deadline_evidence,
)


@pytest.mark.parametrize("text, value", [
    ("The deadline for API handoff is on 18 September 2026.", "2026-09-18"),
    ("Deadline for API handoff: 2026-09-18.", "2026-09-18"),
    ("The API handoff deadline is 18 Sep 2026.", "2026-09-18"),
    ("API handoff is due by September 18, 2026.", "2026-09-18"),
    ("The deadline for API handoff was moved from 17 September 2026 to 18 September 2026.", "2026-09-18"),
])
def test_same_task_has_an_explicit_complete_deadline(text, value):
    assert deadline_subject(text).casefold().removeprefix("the ") == "api handoff"
    assert deadline_attribution_reason(text, text, value, "Api-handOff") is None
    assert is_explicit_deadline_evidence(text, text, value)


@pytest.mark.parametrize("text", [
    "The API handoff meeting is on 18 September 2026.",
    "API handoff is due on 18 September.",
    "API handoff is due on 18 September 2026 at noon.",
    "API handoff is due on 18 September 2026 15:30 UTC.",
    "API handoff is due at 2026-09-18T12:30:00+08:00.",
    "API handoff and security signoff are due on 18 September 2026.",
    "API handoff is due on 18 September 2026 or 19 September 2026.",
    "API handoff is due on 18 September 2026, possibly.",
])
def test_unsupported_deadline_forms_cannot_establish_a_date(text):
    assert deadline_subject(text) is None
    assert deadline_attribution_reason(text, text, "2026-09-18", "API handoff") is not None


def test_subject_and_date_must_come_from_the_same_source_statement():
    text = (
        "API handoff is due on 17 September 2026. "
        "Security signoff is due on 18 September 2026."
    )
    assert deadline_attribution_reason(text, text, "2026-09-18", "API handoff") is not None
    assert deadline_attribution_reason(text, text, "2026-09-18", "Security signoff") is None


def test_repeated_value_does_not_make_trimmed_evidence_task_specific():
    text = (
        "API handoff is due on 18 September 2026. "
        "Security signoff is due on 18 September 2026."
    )
    assert deadline_attribution_reason(text, "18 September 2026", "2026-09-18", "API handoff") is not None
    quote = "API handoff is due on 18 September 2026."
    assert deadline_attribution_reason(text, quote, "2026-09-18", "API handoff") is None


def test_previous_value_does_not_support_the_new_deadline():
    text = "The API handoff deadline was moved from 17 September 2026 to 18 September 2026."
    assert deadline_attribution_reason(text, text, "2026-09-17", "API handoff") is not None
    assert deadline_attribution_reason(text, "18 September 2026", "2026-09-18", "API handoff") is None


def test_trimmed_deadline_evidence_cannot_be_used_as_meeting_evidence():
    text = "API handoff is due on 18 September 2026."
    assert is_explicit_deadline_evidence(text, "18 September 2026", "2026-09-18")
    assert not is_explicit_deadline_evidence(text, "18 September", "2026-09-18")


def test_calendar_adapter_dates_are_not_deadline_assertions():
    text = "Event: API handoff\nStarts: 2026-09-18\nEnds: 2026-09-19"
    assert deadline_attribution_reason(text, "Ends: 2026-09-19", "2026-09-19", "API handoff",
        kind="calendar") == "DEADLINE_SOURCE_UNSUPPORTED"
    assert not is_explicit_deadline_evidence(text, "Ends: 2026-09-19", "2026-09-19", kind="calendar")
