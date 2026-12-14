"""Scoped project statuses through the selected-source and review HTTP routes."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.core.fact_models import FactEvidenceLink, FactProposal, FactVersion
from tests.test_fact_deadline_workflow import count, detail, mock_date, resolve
from tests.test_fact_extraction_workflow import workflow
from tests.test_fact_resolution_workflow import PREFIX, review


SUBJECT = "API integration"
IN_PROGRESS = "API integration is in progress."
COMPLETED = "API integration is complete."


def status_candidate(excerpt, *, subject=SUBJECT, value="COMPLETED", original="complete"):
    return {
        "fact_type": "PROJECT_STATUS",
        "subject": subject,
        "value_status": value,
        "original_value": original,
        "modality": "ASSERTION",
        "evidence_text": excerpt,
        "source_context": "DIRECT",
    }


def extract(w, text, *candidates, received_day=1):
    source, message = w.email(text)
    message.received_at = datetime(2026, 9, received_day, tzinfo=timezone.utc)
    w.db.flush()
    if candidates:
        # Fake the provider only. The production endpoint validates the union,
        # checks the evidence, and decides whether to write a candidate.
        w.provider.prepare_fact_bundle.return_value = {
            "summary": "Project update",
            "key_points": [],
            "evidence_text": text,
            "facts": list(candidates),
        }
    result = w.request("email", message.id)
    assert result.status_code == 200, result.text
    return source, result.json()


def entries(bundle):
    return bundle["fact_extraction"]["candidates"]


def match(w, candidate, **kwargs):
    response = resolve(w, detail(w, candidate), **kwargs)
    assert response.status_code == 200, response.text
    return response.json()


def test_scope_survives_extraction_explicit_review_conflict_and_version_history(workflow):
    w = workflow
    source_text = f"Backend work update. {IN_PROGRESS}"
    _, bundle = extract(w, source_text,
        status_candidate(IN_PROGRESS, value="IN_PROGRESS", original="in progress"))
    candidate, = entries(bundle)
    assert candidate["fact_type"] == "PROJECT_STATUS"
    assert candidate["value_status"] == "IN_PROGRESS" and candidate["value_date"] is None
    assert candidate["outcome"] == "PROPOSED"
    start, end = (candidate["span"][edge] for edge in ("start", "end"))
    assert source_text[start:end] == IN_PROGRESS
    assert count(w, FactVersion) == 0
    first = match(w, candidate, canonical_key=SUBJECT)
    assert first["identity"]["fact_type"] == "PROJECT_STATUS"
    assert first["identity"]["canonical_key"] == SUBJECT.casefold()
    assert first["proposal"]["relationship"] == "NEW" and first["can_approve"]
    assert first["proposal"]["value_json"] == {"status": "IN_PROGRESS"}
    assert first["evidence"]["excerpt"] == IN_PROGRESS
    approval = review(w, first)
    assert approval.status_code == 200, approval.text
    identity_id = first["identity"]["id"]

    _, repeated = extract(w, IN_PROGRESS,
        status_candidate(IN_PROGRESS, value="IN_PROGRESS", original="in progress"), received_day=2)
    same = match(w, entries(repeated)[0], canonical_key="The API-integration")
    assert same["proposal"]["relationship"] == "SAME" and same["can_approve"]
    assert same["identity"]["id"] == identity_id
    approval = review(w, same)
    assert approval.status_code == 200, approval.text
    assert count(w, FactVersion) == 1 and count(w, FactEvidenceLink) == 2

    _, changed = extract(w, COMPLETED, status_candidate(COMPLETED), received_day=3)
    conflict = match(w, entries(changed)[0], identity_id=identity_id)
    assert conflict["proposal"]["relationship"] == "CONFLICT" and conflict["needs_resolution_reason"]
    assert conflict["current"]["value_json"] == {"status": "IN_PROGRESS"}
    assert conflict["proposal"]["value_json"] == {"status": "COMPLETED"}
    assert review(w, conflict).status_code == 409
    assert count(w, FactVersion) == 1
    approval = review(w, conflict, resolution_reason="The latest update confirms the API integration is complete.")
    assert approval.status_code == 200, approval.text

    history = w.client.get(PREFIX + f"/identities/{identity_id}/history").json()["items"]
    assert [(item["value_json"], item["status"]) for item in history] == [
        ({"status": "COMPLETED"}, "CURRENT"),
        ({"status": "IN_PROGRESS"}, "SUPERSEDED"),
    ]
    assert history[0]["predecessor_id"] == history[1]["id"]
    assert count(w, FactEvidenceLink) == 3
    current = w.client.get(PREFIX + "/memory", params={"view": "current"}).json()["items"]
    assert len(current) == 1
    assert current[0]["identity"]["id"] == identity_id and current[0]["value_status"] == "COMPLETED"

    search = w.client.get("/api/workspace/search", params={"q": SUBJECT, "kind": "fact"})
    assert search.status_code == 200, search.text
    results = search.json()["items"]
    assert {item["status"] for item in results} == {"CURRENT", "SUPERSEDED"}
    assert all(item["identity_id"] == identity_id and item["title"] == "Status of api integration"
               for item in results)
    summary = w.client.get("/api/workspace/summary").json()
    assert summary["fact_current"] == 1


@pytest.mark.parametrize(("source", "excerpt", "subject"), [
    (COMPLETED, COMPLETED, "Project A"),
    ("API integration is not complete.", "API integration is not complete.", SUBJECT),
    (f"If QA signs off, {COMPLETED}", COMPLETED, SUBJECT),
    (f"Original update:\n> {COMPLETED}", COMPLETED, SUBJECT),
    ("API integration is blocked. UI testing is complete.", "UI testing is complete.", SUBJECT),
])
def test_rejects_status_evidence_that_does_not_assert_value_for_the_extracted_scope(workflow, source, excerpt, subject):
    w = workflow
    _, bundle = extract(w, source, status_candidate(excerpt, subject=subject))
    candidate, = entries(bundle)
    assert candidate["outcome"] == "NEEDS_CLARIFICATION" and not candidate["proposal_id"]
    assert candidate["reason_codes"]
    assert count(w, FactProposal) == count(w, FactVersion) == 0


def test_status_and_same_named_deadline_stay_separate_and_selected_scope_is_checked(workflow):
    w = workflow
    deadline = "The deadline for API integration is on 17 September 2026."
    _, bundle = extract(w, f"{COMPLETED} {deadline}",
        status_candidate(COMPLETED), mock_date(deadline, subject=SUBJECT).model_dump())
    typed = {candidate["fact_type"]: candidate for candidate in entries(bundle)}
    saved_deadline = match(w, typed["DEADLINE"], canonical_key=SUBJECT)
    assert review(w, saved_deadline).status_code == 200
    candidate = typed["PROJECT_STATUS"]
    original = detail(w, candidate)
    mismatched = resolve(w, original, identity_id=saved_deadline["identity"]["id"])
    assert mismatched.status_code in {409, 422}, mismatched.text

    wrong_scope = resolve(w, original, canonical_key="Project A")
    if wrong_scope.status_code == 200:
        assert not wrong_scope.json()["can_approve"]
        assert review(w, wrong_scope.json(), resolution_reason="Wrong scope").status_code == 409
    else:
        assert wrong_scope.status_code in {409, 422}, wrong_scope.text
    correct = match(w, candidate, canonical_key=SUBJECT)
    assert correct["identity"]["id"] != saved_deadline["identity"]["id"]
    assert correct["proposal"]["relationship"] == "NEW" and correct["can_approve"]
    assert review(w, correct).status_code == 200
    assert count(w, FactVersion) == 2

    identities = w.client.get(PREFIX + "/identities",
        params={"project_id": w.project.id, "fact_type": "PROJECT_STATUS"})
    assert identities.status_code == 200, identities.text
    assert {item["fact_type"] for item in identities.json()["items"]} == {"PROJECT_STATUS"}


@pytest.mark.parametrize(("sentence", "state"), [
    ("API integration has not started.", "NOT_STARTED"),
    ("API integration is blocked.", "BLOCKED"),
])
def test_demo_provider_preserves_explicit_scoped_status_without_approving_it(workflow, sentence, state):
    w = workflow
    _, bundle = extract(w, sentence)
    candidate, = entries(bundle)
    assert candidate["fact_type"] == "PROJECT_STATUS" and candidate["value_status"] == state
    assert candidate["subject"].casefold() == SUBJECT.casefold()
    assert candidate["evidence_text"] == sentence and candidate["proposal_status"] == "PENDING"
    assert count(w, FactVersion) == 0


def test_changed_source_cannot_be_approved_from_saved_status_review(workflow):
    w = workflow
    source, bundle = extract(w, COMPLETED, status_candidate(COMPLETED))
    staged = match(w, entries(bundle)[0], canonical_key=SUBJECT)
    assert staged["can_approve"]
    source.content = IN_PROGRESS
    w.db.flush()
    denied = review(w, staged)
    assert denied.status_code == 409, denied.text
    assert count(w, FactVersion) == count(w, FactEvidenceLink) == 0


def test_status_edit_rechecks_evidence_against_selected_scope(workflow):
    w = workflow
    unrelated = "UI testing is blocked."
    _, bundle = extract(w, f"{COMPLETED} {unrelated}", status_candidate(COMPLETED))
    staged = match(w, entries(bundle)[0], canonical_key=SUBJECT)
    assert staged["can_approve"]
    path = PREFIX + f"/proposals/{staged['proposal']['id']}"
    edit = w.client.patch(path, json={
        "expected_revision": staged["proposal"]["revision"],
        "value_status": "BLOCKED", "excerpt": unrelated, "request_key": uuid4().hex,
    })
    # A review may decline invalid evidence at edit time or park it until
    # comparison. In either case a different team's evidence cannot publish.
    if edit.status_code == 200:
        assert review(w, staged).status_code == 409
        updated = w.client.get(path).json()
        assert updated["proposal"]["value_json"] == {"status": "BLOCKED"}
        assert not updated["proposal"]["comparison_ready"]
        compared = w.client.post(path + "/compare", json={
            "expected_revision": updated["proposal"]["revision"], "expected_head_id": None,
            "expected_source_fingerprint": updated["evidence"]["source"]["source_fingerprint"],
            "request_key": uuid4().hex,
        })
        assert compared.status_code == 200, compared.text
        assert not compared.json()["can_approve"]
        assert review(w, compared.json(), resolution_reason="Use the edited text").status_code == 409
    else:
        assert edit.status_code in {409, 422}, edit.text
    assert count(w, FactVersion) == count(w, FactEvidenceLink) == 0


def test_conflicting_statuses_from_the_same_source_share_the_normalized_scope(workflow):
    w = workflow
    first = "The API-integration is in progress."
    _, bundle = extract(w, f"{first} {COMPLETED}",
        status_candidate(first, subject="The API-integration", value="IN_PROGRESS", original="in progress"),
        status_candidate(COMPLETED))
    compared = match(w, entries(bundle)[0], canonical_key=SUBJECT)
    assert compared["proposal"]["relationship"] == "UNCLEAR"
    assert not compared["can_approve"]
    assert review(w, compared, resolution_reason="The source disagrees.").status_code == 409
    assert count(w, FactVersion) == 0
