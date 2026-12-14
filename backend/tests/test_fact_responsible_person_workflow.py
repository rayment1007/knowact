"""Explicit ownership through selected-source extraction, comparison, and review."""
from uuid import uuid4

import pytest

from app.core.fact_models import FactEvidenceLink, FactProposal, FactVersion
from tests.test_fact_deadline_workflow import count, detail, resolve
from tests.test_fact_extraction_workflow import workflow
from tests.test_fact_resolution_workflow import PREFIX, review
from tests.test_fact_status_workflow import entries, extract, match


SUBJECT = "release checklist"
FIRST = "Alice Tan and Ben Lim are responsible for release checklist."
REORDERED = "Ben Lim and Alice Tan are responsible for release checklist."
SECOND = "Owner for release checklist: Maya Lee."
INITIAL_PEOPLE = ["Alice Tan", "Ben Lim"]
NEW_PEOPLE = ["Maya Lee"]


def assignment(excerpt, *, subject=SUBJECT, people=INITIAL_PEOPLE, original="Alice Tan and Ben Lim"):
    return {
        "fact_type": "RESPONSIBLE_PERSON",
        "subject": subject,
        "value_people": people,
        "original_value": original,
        "modality": "ASSERTION",
        "evidence_text": excerpt,
        "source_context": "DIRECT",
    }


def test_joint_assignment_reorder_and_reviewed_replacement(workflow):
    w = workflow
    source_text = f"Release update. {FIRST}"
    _, bundle = extract(w, source_text, assignment(FIRST))
    candidate, = entries(bundle)
    assert candidate["fact_type"] == "RESPONSIBLE_PERSON"
    assert candidate["value_people"] == INITIAL_PEOPLE and candidate["outcome"] == "PROPOSED"
    start, end = (candidate["span"][edge] for edge in ("start", "end"))
    assert source_text[start:end] == FIRST
    assert count(w, FactVersion) == 0

    first = match(w, candidate, canonical_key=SUBJECT)
    assert first["identity"]["fact_type"] == "RESPONSIBLE_PERSON"
    assert first["proposal"]["value_json"] == {"people": INITIAL_PEOPLE}
    assert first["proposal"]["relationship"] == "NEW"
    assert first["can_approve"] and first["evidence"]["excerpt"] == FIRST
    approved = review(w, first)
    assert approved.status_code == 200, approved.text
    identity_id = first["identity"]["id"]

    _, bundle = extract(w, REORDERED, assignment(REORDERED,
        people=list(reversed(INITIAL_PEOPLE)), original="Ben Lim and Alice Tan"), received_day=2)
    same = match(w, entries(bundle)[0], identity_id=identity_id)
    assert same["proposal"]["relationship"] == "SAME" and same["can_approve"]
    assert review(w, same).status_code == 200
    assert count(w, FactVersion) == 1 and count(w, FactEvidenceLink) == 2

    _, bundle = extract(w, SECOND, assignment(SECOND, people=NEW_PEOPLE, original="Maya Lee"), received_day=3)
    conflict = match(w, entries(bundle)[0], identity_id=identity_id)
    assert conflict["proposal"]["relationship"] == "CONFLICT"
    assert conflict["needs_resolution_reason"]
    assert conflict["proposal"]["value_json"] == {"people": NEW_PEOPLE}
    assert conflict["current"]["value_json"] == {"people": INITIAL_PEOPLE}
    assert review(w, conflict).status_code == 409
    assert count(w, FactVersion) == 1
    approved = review(w, conflict, resolution_reason="The latest update assigns the checklist to Maya Lee.")
    assert approved.status_code == 200, approved.text

    history = w.client.get(PREFIX + f"/identities/{identity_id}/history").json()["items"]
    assert [(item["value_json"], item["status"]) for item in history] == [
        ({"people": NEW_PEOPLE}, "CURRENT"), ({"people": INITIAL_PEOPLE}, "SUPERSEDED"),
    ]
    assert history[0]["predecessor_id"] == history[1]["id"]
    assert count(w, FactEvidenceLink) == 3
    current = w.client.get(PREFIX + "/memory", params={"view": "current"}).json()["items"]
    assert len(current) == 1 and current[0]["value_people"] == NEW_PEOPLE

    response = w.client.get("/api/workspace/search", params={"q": SUBJECT, "kind": "fact"})
    assert response.status_code == 200, response.text
    by_status = {row["status"]: row for row in response.json()["items"]}
    assert set(by_status) == {"CURRENT", "SUPERSEDED"}
    for status, people in (("CURRENT", NEW_PEOPLE), ("SUPERSEDED", INITIAL_PEOPLE)):
        row = by_status[status]
        assert row["identity_id"] == identity_id
        assert SUBJECT in row["title"].casefold()
        assert all(person in row["excerpt"].split(" · ", 1)[0] for person in people)


@pytest.mark.parametrize(("statement", "people"), [(FIRST, INITIAL_PEOPLE), (SECOND, NEW_PEOPLE)])
def test_demo_extraction_keeps_explicit_owner_names_pending_review(workflow, statement, people):
    _, bundle = extract(workflow, statement)
    candidate, = entries(bundle)
    assert candidate["fact_type"] == "RESPONSIBLE_PERSON"
    assert candidate["subject"].casefold() == SUBJECT
    assert candidate["value_people"] == people
    assert candidate["evidence_text"] == statement and candidate["proposal_status"] == "PENDING"
    assert count(workflow, FactVersion) == 0


@pytest.mark.parametrize(("source", "excerpt", "fields"), [
    (FIRST, FIRST, {"subject": "deployment checklist"}),
    (FIRST, FIRST, {"people": ["Alice Tan"], "original": "Alice Tan"}),
    (FIRST, FIRST, {"people": ["Alice Tan", "Maya Lee"]}),
    (FIRST, "Alice Tan and Ben Lim", {}),
    ("Alice Tan or Ben Lim are responsible for release checklist.",
     "Alice Tan or Ben Lim are responsible for release checklist.", {"original": "Alice Tan or Ben Lim"}),
    ("Alice Tan and Ben Lim may be responsible for release checklist.",
     "Alice Tan and Ben Lim may be responsible for release checklist.", {}),
    ("Alice Tan and Ben Lim are not responsible for release checklist.",
     "Alice Tan and Ben Lim are not responsible for release checklist.", {}),
    ("I am responsible for release checklist.", "I am responsible for release checklist.",
     {"people": ["Alice Tan"], "original": "I"}),
    (f"If approved, {FIRST}", FIRST, {}),
    (f"Forwarded message\n> {FIRST}", FIRST, {}),
    (f"{FIRST[:-1]}? Please confirm.", FIRST[:-1], {}),
])
def test_owner_candidates_need_complete_current_evidence(workflow, source, excerpt, fields):
    _, bundle = extract(workflow, source, assignment(excerpt, **fields))
    candidate, = entries(bundle)
    assert candidate["fact_type"] == "RESPONSIBLE_PERSON"
    assert candidate["outcome"] == "NEEDS_CLARIFICATION"
    assert candidate["reason_codes"] and candidate["proposal_id"] is None
    assert count(workflow, FactProposal) == count(workflow, FactVersion) == 0


def test_match_to_another_work_scope_cannot_be_approved(workflow):
    _, bundle = extract(workflow, FIRST, assignment(FIRST))
    original = detail(workflow, entries(bundle)[0])
    wrong_scope = resolve(workflow, original, canonical_key="deployment checklist")
    if wrong_scope.status_code == 200:
        assert not wrong_scope.json()["can_approve"]
        assert review(workflow, wrong_scope.json(), resolution_reason="Use the wrong scope.").status_code == 409
    else:
        assert wrong_scope.status_code in {409, 422}, wrong_scope.text
    assert count(workflow, FactVersion) == count(workflow, FactEvidenceLink) == 0


def test_partial_owner_edit_cannot_publish(workflow):
    _, bundle = extract(workflow, FIRST, assignment(FIRST))
    staged = match(workflow, entries(bundle)[0], canonical_key=SUBJECT)
    assert staged["can_approve"]
    path = PREFIX + f"/proposals/{staged['proposal']['id']}"
    request = {
        "expected_revision": staged["proposal"]["revision"],
        "value_people": ["Alice Tan"], "excerpt": FIRST, "request_key": uuid4().hex,
    }
    assert workflow.client.patch(path, json={**request, "value_choice": "Use PostgreSQL"}).status_code == 422
    edited = workflow.client.patch(path, json=request)
    if edited.status_code == 200:
        assert review(workflow, staged).status_code == 409
        updated = workflow.client.get(path).json()
        assert not updated["proposal"]["comparison_ready"]
        compared = workflow.client.post(path + "/compare", json={
            "expected_revision": updated["proposal"]["revision"], "expected_head_id": None,
            "expected_source_fingerprint": updated["evidence"]["source"]["source_fingerprint"],
            "request_key": uuid4().hex,
        })
        assert compared.status_code == 200, compared.text
        assert not compared.json()["can_approve"]
        assert review(workflow, compared.json(), resolution_reason="Choose a subset.").status_code == 409
    else:
        assert edited.status_code in {409, 422}, edited.text
    assert count(workflow, FactVersion) == count(workflow, FactEvidenceLink) == 0


def test_changed_source_cannot_approve_previously_compared_ownership(workflow):
    source, bundle = extract(workflow, FIRST, assignment(FIRST))
    staged = match(workflow, entries(bundle)[0], canonical_key=SUBJECT)
    assert staged["can_approve"]
    source.content = SECOND
    workflow.db.flush()
    assert review(workflow, staged).status_code == 409
    assert count(workflow, FactVersion) == count(workflow, FactEvidenceLink) == 0
