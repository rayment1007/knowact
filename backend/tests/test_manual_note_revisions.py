from uuid import UUID

import pytest
from fastapi import HTTPException

from app.core.fact_models import FactEvidence
from app.core.models import User
from tests.test_fact_memory_service import memory
from tests.test_cwi_calendar_routes import _login


def test_note_editions_pin_evidence_and_reject_stale_edit_and_review(client, db_session, seeded_user, memory):
    _login(client, seeded_user)
    content = "The UAT review is on 17 September 2026."
    note = client.post("/api/source-items", json={"title": "UAT", "content": content, "source_type": "MANUAL"}).json()
    uid = note["id"]
    path = f"/api/source-items/{uid}"
    original = client.get(path + "/revisions/1").json()
    assert original["content"] == content and original["title"] == "UAT"
    item = memory.service.propose(project_id=memory.project.id, canonical_key="uat-review",
        source_kind="source", source_id=UUID(uid), excerpt=content, value_date="2026-09-17")
    memory.service.record_comparison(item.id, revision=item.revision, expected_head_id=None, relationship="NEW")
    evidence = db_session.get(FactEvidence, item.evidence_id)
    assert evidence.locator_json["manual_revision"] == 1
    evidence.locator_json = {k: v for k, v in evidence.locator_json.items() if k != "manual_revision"}
    db_session.flush()
    assert client.post(path + "/classify").is_success
    draft = client.post(f"/api/workspace/source/source/{uid}/proposals", json={"target": "knowledge"}).json()
    update = dict(expected_revision=1, title="Revised UAT", content="The UAT review is on 18 September 2026.")
    assert client.patch(path, json=update).json()["revision"] == 2
    assert client.patch(path, json={**update, "title": "Stale browser tab"}).status_code == 409
    assert client.get(path + "/revisions/1").json() == original
    assert client.get(path + "/revisions/2").json()["content"] == update["content"]
    assert client.post(path + "/confirm-classification").status_code == 409
    assert db_session.get(FactEvidence, evidence.id).locator_json["manual_revision"] == 1
    assert client.patch(path, json=dict(expected_revision=2, title="UAT", content=content)).json()["revision"] == 3
    assert client.patch(path, json=dict(expected_revision=3, title="UAT", content=content)).json()["revision"] == 3
    assert client.get(path + "/revisions?limit=1&offset=1").json()["items"][0]["revision"] == 2
    assert client.get(path + "/revisions/4").status_code == 404
    assert client.post(path + "/classify").json()["source_revision"] == 3
    assert client.post(path + "/confirm-classification").is_success
    assert client.patch(path, json=dict(expected_revision=3, title="New title", content=content)).is_success
    assert client.post(path + "/extract").status_code == 409
    assert client.post(f"/api/workspace/proposals/{draft['id']}/approve", json={"version": draft["version"], "payload": draft["payload"]}).status_code == 409
    with pytest.raises(HTTPException) as refused:
        memory.service.review(item.id, **memory.request(item))
    assert refused.value.status_code == 409


def test_notes_are_private_and_imported_sources_read_only(client, db_session, seeded_user, memory):
    from app.core.services.manual_notes import history
    _login(client, seeded_user)
    user = seeded_user["user"]
    peer = User(organization_id=user.organization_id, email="peer-note@example.test", full_name="Peer", password_hash="unused", role="MEMBER")
    db_session.add(peer)
    db_session.flush()
    note = client.post("/api/source-items", json={"title": "Private", "content": "First", "source_type": "MANUAL"}).json()
    with pytest.raises(HTTPException) as denied:
        history(db_session, peer, UUID(note["id"]), 0, 10)
    assert denied.value.status_code == 404
    raw, _ = memory.email("Imported body")
    raw.source_type = "MANUAL"
    db_session.flush()
    payload = dict(expected_revision=1, title="Changed", content="Second")
    assert client.patch(f"/api/source-items/{raw.id}", json=payload).status_code == 409
    assert client.get(f"/api/source-items/{raw.id}/revisions/1").status_code == 409
    assert client.get(f"/api/workspace/source/source/{raw.id}").json()["metadata"]["editable_note"] is False
    assert client.patch("/api/source-items/" + note["id"], json={**payload, "content": " "}).status_code == 422
