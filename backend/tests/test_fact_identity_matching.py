"""A name suggestion is read-only. A reusable alias has a reviewed source."""
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core.fact_models import FactEvidence, FactIdentity, FactProposal, FactResolution, FactReview, FactVersion
from app.core.services.fact_identity_matching import identity_suggestions
from app.core.services.fact_lifecycle import purge_fact_origin
from tests.test_fact_extraction_workflow import workflow
from tests.test_fact_memory_routes import _graph
from tests.test_fact_memory_service import memory
from tests.test_fact_resolution_service import approve, candidate, count, resolve
from tests.test_fact_resolution_workflow import PREFIX, extract
from tests.test_fact_workspace_views import _other


CANONICAL = "User Acceptance Testing review"
ALIAS = "UAT review"


def named_candidate(m, name, *, day=1):
    return candidate(m, f"{name} is on 17 September 2026.", subject=name, day=day)[0]


def suggest(m, item):
    return identity_suggestions(m.db, m.user, item.id, m.project.id)["items"]


def test_alias_is_grounded_reviewed_and_revalidated_after_purge(memory):
    m = memory
    baseline = resolve(m, named_candidate(m, CANONICAL), canonical_key=CANONICAL)
    approve(m, baseline)
    item = named_candidate(m, ALIAS, day=2)
    counts = [count(m, model) for model in (FactProposal, FactResolution, FactReview, FactVersion)]
    assert [(r["id"], r["reason"]) for r in suggest(m, item)] == [(baseline.identity_id, "RELATED_WORDS")]
    assert counts == [count(m, model) for model in (FactProposal, FactResolution, FactReview, FactVersion)]
    choice = dict(canonical_key=None, identity_id=baseline.identity_id)
    unconfirmed = resolve(m, item, **choice)
    assert not unconfirmed.comparison_json["can_approve"]
    assert unconfirmed.comparison_json["reason_codes"] == ["IDENTITY_NAME_UNCONFIRMED"]
    with pytest.raises(HTTPException):
        approve(m, unconfirmed, resolution_reason="A ranking alone is insufficient.")
    explicit = resolve(m, item, **choice, confirm_alias=True, request_key="confirm-name")
    assert resolve(m, item, **choice, confirm_alias=True, request_key="confirm-name").id == explicit.id
    with pytest.raises(HTTPException) as caught:
        resolve(m, item, **choice, request_key="confirm-name")
    assert caught.value.status_code == 409
    assert explicit.relationship == "SAME"
    independent = named_candidate(m, ALIAS, day=3)
    assert suggest(m, independent)[0]["reason"] == "RELATED_WORDS"
    receipt = approve(m, explicit)
    assert receipt.detail["reviewed_alias_key"] == ALIAS.casefold()
    assert suggest(m, independent)[0]["reason"] == "REVIEWED_ALIAS"
    reuse = resolve(m, independent, **choice)
    assert reuse.relationship == "SAME" and reuse.comparison_json["can_approve"]
    assert "reviewed_alias_key" not in reuse.extraction_context
    purge_fact_origin(m.db, owner_id=m.user.id, org_id=m.user.organization_id,
        snapshot_id=m.db.get(FactEvidence, explicit.evidence_id).snapshot_id)
    assert suggest(m, independent)[0]["reason"] == "RELATED_WORDS"
    with pytest.raises(HTTPException) as caught:
        approve(m, reuse)
    assert caught.value.status_code == 409 and count(m, FactVersion) == 1


def test_explicit_alias_cannot_substitute_for_the_named_source_or_occurrence(memory):
    m = memory
    baseline = resolve(m, named_candidate(m, CANONICAL), canonical_key=CANONICAL, occurrence_key="release 1")
    approve(m, baseline)
    choice = dict(identity_id=baseline.identity_id, canonical_key=None, confirm_alias=True)
    for text in ("The Release 2 UAT review is on 17 September 2026.",
                 "Different meeting is on 17 September 2026."):
        item = candidate(m, text, subject=ALIAS)[0]
        result = resolve(m, item, **choice)
        assert not result.comparison_json["can_approve"]
        with pytest.raises(HTTPException):
            approve(m, result, resolution_reason="Same name")
    assert count(m, FactVersion) == count(m, FactReview) == 1


def test_suggestions_enforce_owner_project_type_and_result_limit(workflow):
    w = workflow
    _, original = extract(w, "UAT review is on 17 September 2026.", 1)
    url = PREFIX + f"/proposals/{original['proposal']['id']}/identity-suggestions"
    other_project, _, other_pending, _ = _graph(w.db, _other(w.db, w.user), "Private")
    assert w.client.get(url, params={"project_id": str(other_project.id)}).status_code == 404
    assert w.client.get(PREFIX + f"/proposals/{other_pending.id}/identity-suggestions",
        params={"project_id": str(w.project.id)}).status_code == 404
    project, _, pending, _ = _graph(w.db, w.user, "Selected project")
    scope = dict(organization_id=w.user.organization_id, workspace_owner_id=w.user.id)
    for index in range(8):
        identity = FactIdentity(**scope, project_id=project.id,
            fact_type="DECISION" if index == 7 else "MEETING_TIME",
            canonical_key=f"uat review {index}" if index else "uat review")
        w.db.add(identity)
        w.db.flush()
        w.db.add(FactProposal(**scope, identity_id=identity.id, evidence_id=pending.evidence_id,
            value_json={"date": "2026-09-17"}, status="PENDING"))
    w.db.flush()
    assert w.client.get(url, params={"project_id": str(w.project.id)}).json()["items"] == []
    response = w.client.get(url, params={"project_id": str(project.id)})
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["restricted"] and len(page["items"]) == 6
    assert page["items"][0]["canonical_key"] == "uat review" and page["items"][0]["reason"] == "EXACT_NAME"
    assert {r["fact_type"] for r in page["items"]} == {"MEETING_TIME"}
    assert w.client.get(PREFIX + f"/proposals/{uuid4()}/identity-suggestions",
        params={"project_id": str(project.id)}).status_code == 404


def test_reviewed_status_alias_survives_edit_and_never_transfers_to_another_identity(workflow):
    from tests.test_fact_resolution_workflow import review
    from tests.test_fact_status_workflow import entries, extract as status_extract, match

    w = workflow
    def status(name, day):
        _, bundle = status_extract(w, f"{name} is blocked.", received_day=day)
        return entries(bundle)[0]

    first = match(w, status("Database integration", 1), canonical_key="Database integration")
    second = match(w, status("Delivery plan", 1), canonical_key="Delivery plan")
    for baseline in (first, second):
        assert review(w, baseline).status_code == 200
    alias = status("DB integration", 2)
    chosen = match(w, alias, identity_id=first["identity"]["id"], confirm_alias=True)
    assert chosen["proposal"]["relationship"] == "SAME"
    url = PREFIX + f"/proposals/{chosen['proposal']['id']}"
    edited = w.client.patch(url, json={"expected_revision": chosen["proposal"]["revision"],
        "value_status": "BLOCKED", "excerpt": "DB integration is blocked.", "request_key": uuid4().hex})
    assert edited.status_code == 200, edited.text
    pending = w.client.get(url).json()
    result = w.client.post(url + "/compare", json={"expected_revision": pending["proposal"]["revision"],
        "expected_head_id": pending["current"]["id"],
        "expected_source_fingerprint": pending["evidence"]["source"]["source_fingerprint"],
        "request_key": uuid4().hex})
    assert result.status_code == 200 and result.json()["can_approve"], result.text
    assert review(w, result.json()).status_code == 200
    independent = status("DB integration", 3)
    wrong = match(w, independent, identity_id=second["identity"]["id"])
    assert not wrong["can_approve"] and review(w, wrong, resolution_reason="Another scope").status_code == 409
    right = match(w, independent, identity_id=first["identity"]["id"])
    assert right["can_approve"] and review(w, right).status_code == 200
