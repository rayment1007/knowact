"""Deadline dates through selected-source extraction and manual review routes."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.core.fact_models import FactEvidenceLink, FactProposal, FactVersion
from app.core.models import BusinessEntity
from app.core.services.fact_extraction_contract import AtomicDateCandidate, FactBundleOutput
from tests.test_fact_extraction_workflow import workflow
from tests.test_fact_resolution_workflow import PREFIX, review
from tests.test_fact_workspace_views import _other


SUBJECT = "API handoff"
FIRST = "The deadline for API handoff is on 17 September 2026."


def mock_date(excerpt, *, fact_type="DEADLINE", subject=SUBJECT, day=17,
              value_text=None, previous_date=None, change_cue=None):
    return AtomicDateCandidate(fact_type=fact_type, subject=subject, occurrence=None,
        value_date=f"2026-09-{day:02d}" if day is not None else None,
        original_value=value_text if value_text is not None else f"{day} September 2026",
        modality="ASSERTION", previous_value_date=previous_date, change_cue=change_cue,
        evidence_text=excerpt, source_context="DIRECT")


def extract(w, source, *candidates, received_day=1):
    _, message = w.email(source)
    message.received_at = datetime(2026, 9, received_day, tzinfo=timezone.utc)
    w.db.flush()
    if candidates:
        w.provider.prepare_fact_bundle.return_value = FactBundleOutput(
            summary="Project dates", key_points=[], evidence_text=source, facts=list(candidates))
    response = w.request("email", message.id)
    assert response.status_code == 200, response.text
    return response.json()


def detail(w, candidate):
    assert candidate["proposal_id"], candidate
    response = w.client.get(PREFIX + f"/proposals/{candidate['proposal_id']}")
    assert response.status_code == 200, response.text
    return response.json()


def resolve(w, original, **match):
    return w.client.post(PREFIX + f"/proposals/{original['proposal']['id']}/resolve", json={
        "expected_revision": original["proposal"]["revision"],
        "expected_source_fingerprint": original["evidence"]["source"]["source_fingerprint"],
        "project_id": str(w.project.id), "request_key": uuid4().hex, **match})


def count(w, model):
    return w.db.scalar(select(func.count()).select_from(model))


def test_deadline_uses_its_own_identity_and_keeps_explicit_evidence_and_versions(workflow):
    w = workflow
    meeting = "The API handoff meeting is on 19 September 2026."
    source = f"{FIRST} {meeting}"
    bundle = extract(w, source, mock_date(FIRST), mock_date(meeting, fact_type="MEETING_TIME", day=19))
    candidates = {item["fact_type"]: item for item in bundle["fact_extraction"]["candidates"]}
    assert set(candidates) == {"MEETING_TIME", "DEADLINE"}
    assert count(w, FactVersion) == 0

    initial_deadline = candidates["DEADLINE"]
    assert initial_deadline["occurrence"] is None and initial_deadline["evidence_text"] == FIRST
    start, end = (initial_deadline["span"][edge] for edge in ("start", "end"))
    assert source[start:end] == FIRST
    deadline = detail(w, initial_deadline)
    meeting_response = resolve(w, detail(w, candidates["MEETING_TIME"]), canonical_key=SUBJECT)
    assert meeting_response.status_code == 200, meeting_response.text
    own_meeting = meeting_response.json()
    assert own_meeting["proposal"]["relationship"] == "NEW" and own_meeting["can_approve"]
    assert review(w, own_meeting).status_code == 200

    incorrect = resolve(w, deadline, identity_id=own_meeting["identity"]["id"])
    assert incorrect.status_code in {409, 422}, incorrect.text
    first_response = resolve(w, deadline, canonical_key=SUBJECT)
    assert first_response.status_code == 200, first_response.text
    first = first_response.json()
    identity = first["identity"]["id"]
    assert identity != own_meeting["identity"]["id"]
    assert first["identity"]["fact_type"] == "DEADLINE"
    assert first["proposal"]["relationship"] == "NEW" and first["can_approve"]
    assert review(w, first).status_code == 200

    same_text = "API handoff is due on 17 September 2026."
    same_bundle = extract(w, same_text, mock_date(same_text), received_day=2)
    same_response = resolve(w, detail(w, same_bundle["fact_extraction"]["candidates"][0]), identity_id=identity)
    assert same_response.status_code == 200, same_response.text
    same = same_response.json()
    assert same["proposal"]["relationship"] == "SAME" and same["can_approve"]
    assert review(w, same).status_code == 200
    assert count(w, FactVersion) == 2 and count(w, FactEvidenceLink) == 3

    moved = "The deadline for API handoff was moved from 17 September 2026 to 18 September 2026."
    revision_bundle = extract(w, moved, mock_date(moved, day=18,
        previous_date="2026-09-17", change_cue="moved from"), received_day=3)
    revision_response = resolve(w, detail(w, revision_bundle["fact_extraction"]["candidates"][0]), identity_id=identity)
    assert revision_response.status_code == 200, revision_response.text
    revision = revision_response.json()
    assert revision["proposal"]["relationship"] == "REVISION" and revision["can_approve"]
    assert revision["current"]["value_json"]["date"] == "2026-09-17"
    assert review(w, revision).status_code == 200

    history = w.client.get(PREFIX + f"/identities/{identity}/history").json()["items"]
    assert [(v["value_json"]["date"], v["status"]) for v in history] == [
        ("2026-09-18", "CURRENT"), ("2026-09-17", "SUPERSEDED")]
    assert history[0]["predecessor_id"] == history[1]["id"]
    saved_meeting = w.client.get(PREFIX + f"/identities/{own_meeting['identity']['id']}/current").json()["current"]
    assert saved_meeting["value_json"]["date"] == "2026-09-19"

    search = w.client.get("/api/workspace/search", params={"q": "deadline", "kind": "fact"})
    assert search.status_code == 200, search.text
    items = search.json()["items"]
    assert {item["status"] for item in items} == {"CURRENT", "SUPERSEDED"}
    assert all(item["identity_id"] == identity and item["title"] == "Deadline for api handoff" for item in items)

    own = w.client.get(PREFIX + "/identities", params={"project_id": w.project.id, "fact_type": "DEADLINE"})
    assert own.status_code == 200, own.text
    assert [item["id"] for item in own.json()["items"]] == [identity]
    colleague = _other(w.db, w.user)
    private = BusinessEntity(organization_id=colleague.organization_id, workspace_owner_id=colleague.id,
        entity_type="PROJECT", name="Other project")
    w.db.add(private)
    w.db.flush()
    forbidden = w.client.get(PREFIX + "/identities", params={"project_id": private.id, "fact_type": "DEADLINE"})
    assert forbidden.status_code == 404


@pytest.mark.parametrize("source,excerpt,changes", [
    (f"{FIRST} The deadline for QA report is on 18 September 2026.",
     "The deadline for QA report is on 18 September 2026.", {"day": 18}),
    (f"Subject to approval, {FIRST}", FIRST, {}),
    ("The deadline for API handoff is on 17 September.",
     "The deadline for API handoff is on 17 September.", {"day": None, "value_text": "17 September"}),
    ("The deadline for API handoff is on 17 September 2026 at 17:30 UTC.",
     "The deadline for API handoff is on 17 September 2026", {}),
    ("The API handoff meeting is on 17 September 2026.",
     "The API handoff meeting is on 17 September 2026.", {}),
])
def test_unsupported_deadline_evidence_never_creates_an_approvable_candidate(workflow, source, excerpt, changes):
    w = workflow
    bundle = extract(w, source, mock_date(excerpt, **changes))
    (item,) = bundle["fact_extraction"]["candidates"]
    assert item["fact_type"] == "DEADLINE" and not item["proposal_id"]
    assert item["outcome"] == "NEEDS_CLARIFICATION"
    assert count(w, FactProposal) == count(w, FactVersion) == 0


def test_manual_deadline_identity_must_match_evidence(workflow):
    w = workflow
    bundle = extract(w, FIRST, mock_date(FIRST))
    original = detail(w, bundle["fact_extraction"]["candidates"][0])
    wrong = resolve(w, original, canonical_key="QA report")
    if wrong.status_code == 200:
        wrong_detail = wrong.json()
        assert not wrong_detail["can_approve"]
        assert review(w, wrong_detail, resolution_reason="Use the extracted date.").status_code == 409
    else:
        assert wrong.status_code in {409, 422}, wrong.text
    assert count(w, FactVersion) == 0


@pytest.mark.parametrize("subject", ["API handoff", "The project proposal"])
def test_offline_provider_creates_an_unconfirmed_deadline_from_explicit_due_wording(workflow, subject):
    w = workflow
    text = f"{subject} is due on 17 September 2026."
    bundle = extract(w, text)
    (item,) = bundle["fact_extraction"]["candidates"]
    assert item["fact_type"] == "DEADLINE" and item["evidence_text"] == text
    assert item["proposal_status"] == "PENDING"
    assert count(w, FactVersion) == 0
    resolved = resolve(w, detail(w, item), canonical_key=subject)
    assert resolved.status_code == 200 and resolved.json()["can_approve"], resolved.text
    assert review(w, resolved.json()).status_code == 200
