"""Phase 5 regression tests for explicit adoption of revised evidence."""
from uuid import UUID

import pytest

from app.core.models import ActionItem, KnowledgeItem
from tests.test_copilot_fact_memory import ask, ready
from tests.test_cwi_copilot_routes import cwi_client
from tests.test_fact_extraction_workflow import workflow
from tests.test_fact_memory_service import memory
from tests.test_fact_resolution_workflow import extract, resolve, review


def test_source_action_rechecks_latest_evidence_and_preserves_user_edits(workflow):
    w = workflow
    bundle, original = extract(w, "UAT review is on 17 September 2026.", 1)
    identity = resolve(w, original)
    assert review(w, identity).is_success
    path = f"/api/workspace/source/email/{bundle['source_id']}/proposals"
    request = {"target": "action", "project_id": str(w.project.id)}
    proposal = w.client.post(path, json=request).json()
    assert proposal["dependency_facts"][0]["value"]["date"] == "2026-09-17"
    values = {"title": "Prepare handover", "description": "Keep my notes", "due_date": "2026-09-17"}
    accepted = w.client.post(f"/api/workspace/proposals/{proposal['id']}/approve",
                             json={"version": proposal["version"], "payload": values})
    assert accepted.is_success
    action_id = accepted.json()["result_id"]
    pending = w.client.post(path, json=request).json()
    _, revised = extract(w, "UAT review was rescheduled from 17 September 2026 to 18 September 2026.", 2)
    assert review(w, resolve(w, revised, identity["identity"]["id"])).is_success
    old_approval = w.client.post(f"/api/workspace/proposals/{pending['id']}/approve",
                                 json={"version": pending["version"], "payload": values})
    assert old_approval.status_code == 409
    replacement = w.client.post(path, json=request).json()
    assert replacement["id"] != pending["id"] and replacement["dependency_facts"][0]["value"]["date"] == "2026-09-18"
    assert str(w.db.get(ActionItem, UUID(action_id)).due_date) == "2026-09-17"
    action_path = f"/api/workspace/actions/{action_id}"
    preview = w.client.get(action_path + "/context").json()["dependency_review"]
    assert preview["facts"][0]["value"]["date"] == "2026-09-18"
    body = {**values, "due_date": "2026-09-18", "token": preview["token"]}
    assert w.client.post(action_path + "/review-dependencies", json={**body, "token": "0"*64}).status_code == 409
    accepted = w.client.post(action_path + "/review-dependencies", json=body)
    assert accepted.is_success and accepted.json()["dependency_stale"] is False
    item = w.db.get(ActionItem, UUID(action_id))
    assert (str(item.due_date), item.description) == ("2026-09-18", "Keep my notes")
    assert w.client.post(action_path + "/review-dependencies", json=body).status_code == 409


@pytest.mark.parametrize("kind", ["email", "knowledge"])
def test_copilot_cannot_confirm_after_raw_or_general_context_changes(ready, kind):
    client, m = ready
    if kind == "email":
        source, message = m.email("Prepare the Orion release.")
        message.subject = "Orion release"
    else:
        source = KnowledgeItem(organization_id=m.user.organization_id, workspace_owner_id=m.user.id,
                               status="CONFIRMED", summary="Prepare the Orion release.",
                               evidence_text="QA requested handover.", knowledge_type="CONTEXT")
        m.db.add(source)
    m.db.flush()
    suggestion = ask(client, "Create a task for the Orion release", intent="ACT")["suggested_artifact"]
    assert suggestion and suggestion["artifact_id"]
    if kind == "email":
        source.content = "QA cancelled the Orion release."
    else:
        source.summary = "QA cancelled the Orion release."
    m.db.flush()
    result = client.post("/api/copilot/confirm", json={"artifact_id": suggestion["artifact_id"],
                                                       "expected_revision": suggestion["revision"]})
    assert result.status_code == 409
    assert m.db.query(ActionItem).count() == 0
