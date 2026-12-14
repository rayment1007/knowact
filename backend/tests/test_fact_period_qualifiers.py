import pytest

from app.core.services.fact_effective_period import period_problem, source_bounds


CLAIM = "UAT review is on 17 September 2026."
HEADING = "Effective from 2099-01-01T08:00:00+08:00:"
BOUNDS = {"effective_from": "2099-01-01T00:00:00Z"}


@pytest.mark.parametrize("separator", ["\n", "\r\n", "\r", "\u2028"])
def test_blank_line_after_heading_does_not_drop_the_effective_time(separator):
    text = separator.join((HEADING, "", CLAIM))
    assert source_bounds(text, "17 September 2026") == BOUNDS
    assert period_problem(text, CLAIM, {"date": "2026-09-17"}) == "EFFECTIVE_PERIOD_CHANGED"
    assert period_problem(text, CLAIM, {"date": "2026-09-17", **BOUNDS}) == "NOT_YET_EFFECTIVE"


@pytest.mark.parametrize("tail", [
    "\nThis change takes effect tomorrow.",
    "\n\nIt expires next week.",
    "\nuntil 2099-02-15.",
    "\nAdditional changes are planned.\nThese updates apply from tomorrow.",
    "\nThe restriction takes effect tomorrow.",
])
def test_trimming_a_trailing_qualification_keeps_all_claims_pending(tail):
    assert source_bounds(CLAIM + tail, "17 September 2026") is None
    assert period_problem(CLAIM + tail, CLAIM, {}) == "EFFECTIVE_TIME_UNSUPPORTED"


def test_duplicate_statement_at_different_effective_times_is_ambiguous_in_both_orders():
    qualified = HEADING + "\n\n" + CLAIM
    for source in (CLAIM + "\n\n" + qualified, qualified + "\n\n" + CLAIM):
        assert source_bounds(source, CLAIM) is None
    assert source_bounds(qualified + "\n\n" + qualified, CLAIM) == BOUNDS


def test_conflicting_consecutive_headings_require_clarification():
    assert source_bounds(HEADING + "\nValid from 2000-01-01T00:00:00Z:\n" + CLAIM, CLAIM) is None


def test_independent_paragraph_and_new_heading_do_not_qualify_an_earlier_claim():
    source = "\n".join([CLAIM, HEADING, "The other meeting is annual.", "", "Budget is approved."])
    assert source_bounds(source, CLAIM) == {}
    assert source_bounds(source, "The other meeting is annual.") == BOUNDS
    assert source_bounds(source, "Budget is approved.") == {}


def test_grounded_followup_requires_explicit_zone_and_agreement_with_heading():
    tail = "\nThis change takes effect on 2099-01-01T00:00Z until 2099-03-01T00:00Z."
    assert source_bounds(CLAIM + tail, CLAIM) == {**BOUNDS, "effective_until": "2099-03-01T00:00:00Z"}
    assert source_bounds(HEADING + "\n" + CLAIM + tail, CLAIM) is None
    assert source_bounds(CLAIM + tail.replace("T00:00Z", "T00:00"), CLAIM) is None
