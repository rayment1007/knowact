"""Regression panel fixed before changing the parser. Synthetic emails only."""
import pytest
from sqlalchemy import select

from app.core.fact_models import FactVersion
from tests.test_fact_extraction_workflow import workflow
from tests.test_fact_resolution_workflow import review
from tests.test_fact_status_workflow import entries, extract, match


# All dates represent email authoring order. The candidate never approves itself.
@pytest.mark.parametrize(("initial", "update", "subject"), [
    ("The planning meeting is on 2 March 2028.", "The planning meeting previously scheduled for 2 March 2028 has been moved to 6 March 2028.", "planning meeting"),
    ("Parcel release deadline is 8 May 2028.", "The Parcel release deadline was brought forward from 8 May 2028 to 5 May 2028.", "Parcel release"),
    ("Press kit deadline is 8 May 2028.", "For the Press kit, 11 May 2028 replaces the previous submission deadline of 8 May 2028.", "Press kit"),
    ("Lift survey is blocked.", "The team changed the Lift survey status from blocked to in progress.", "Lift survey"),
    ("Decision for label coating: gloss.", "The label coating decision was revised from gloss to matte.", "label coating"),
    ("Decision for tray color: blue.", "For tray color, we rescinded the earlier choice of blue and approved sage.", "tray color"),
    ("Owner for parcel register: Ella Chan.", "Nora Lim has taken over parcel register from Ella Chan.", "parcel register"),
])
def test_newer_explicit_replacement(workflow, initial, update, subject):
    _, original = extract(workflow, initial, received_day=1)
    initial_match = match(workflow, entries(original)[0], canonical_key=subject)
    assert review(workflow, initial_match).status_code == 200
    _, later = extract(workflow, update, received_day=2)
    candidate, = entries(later)
    result = match(workflow, candidate, identity_id=initial_match["identity"]["id"])
    assert result["proposal"]["relationship"] == "REVISION", result.get("assessment", result)
    assert len(workflow.db.scalars(select(FactVersion)).all()) == 1
    assert review(workflow, result).status_code == 200


@pytest.mark.parametrize(("initial", "update", "subject", "day"), [
    ("Parcel release deadline is 8 May 2028.", "The Parcel release deadline was brought forward from 9 May 2028 to 5 May 2028.", "Parcel release", 3),
    ("Decision for tray color: blue.", "For tray color, we rescinded the earlier choice of blue and approved sage.", "tray color", 1),
    ("Lift survey is blocked.", "If approved, we will change the Lift survey status from blocked to completed.", "Lift survey", 3),
    ("Owner for parcel register: Ella Chan.", "Nora Lim might take over parcel register from Ella Chan.", "parcel register", 3),
    ("The planning meeting is on 2 March 2028.", "The planning meeting previously scheduled for 2 March 2028 might be moved to 6 March 2028.", "planning meeting", 3),
    ("Press kit deadline is 8 May 2028.", "For the Press kit and the Badge kit, 11 May 2028 replaces the previous submission deadline of 8 May 2028.", "Press kit", 3),
    ("Lift survey is blocked.", "The team changed the lift inspection status from blocked to completed.", "Lift survey", 3),
])
def test_uncertain_replacement_keeps_current_version(workflow, initial, update, subject, day):
    _, original = extract(workflow, initial, received_day=2)
    initial_match = match(workflow, entries(original)[0], canonical_key=subject)
    assert review(workflow, initial_match).status_code == 200
    _, later = extract(workflow, update, received_day=day)
    for candidate in entries(later):
        if candidate.get("proposal_id"):
            result = match(workflow, candidate, identity_id=initial_match["identity"]["id"])
            assert result["proposal"]["relationship"] != "REVISION"
    assert len(workflow.db.scalars(select(FactVersion)).all()) == 1
