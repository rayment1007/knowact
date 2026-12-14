from datetime import datetime, timezone
from uuid import UUID, uuid4

from app.config import get_settings
from app.core.models import User
from app.modules.cwi.models import ExternalOperation
from tests.test_cwi_calendar_routes import _login
from tests.test_fact_memory_service import memory


def test_activity_links_reviewed_edition_fact_result_and_redacted_operation(client, db_session, seeded_user, memory, monkeypatch):
    monkeypatch.setattr(get_settings(), "fact_memory_enabled", True)
    _login(client, seeded_user)
    note_text = "The UAT review is on 17 September 2026."
    note = client.post("/api/source-items", json={"source_type": "MANUAL", "title": "UAT timeline", "content": note_text}).json()
    proposal = memory.service.propose(project_id=memory.project.id, canonical_key="uat-review", source_kind="source",
        source_id=UUID(note["id"]), excerpt=note_text, value_date="2026-09-17")
    memory.service.record_comparison(proposal.id, revision=proposal.revision, expected_head_id=None, relationship="NEW")
    reviewed = memory.service.review(proposal.id, **memory.request(proposal))
    version_id = str(reviewed.result_version_id)
    generated = client.post(f"/api/workspace/source/source/{note['id']}/proposals",
                            json={"target": "action", "project_id": str(memory.project.id)}).json()
    approved = client.post(f"/api/workspace/proposals/{generated['id']}/approve",
                           json={"version": generated["version"], "payload": generated["payload"]})
    assert approved.is_success, approved.text
    action_id = approved.json()["result_id"]
    # Store the same approval envelope the Gmail service persists. The UI must display only reviewable fields.
    op = ExternalOperation(organization_id=memory.user.organization_id, user_id=memory.user.id,
        target_id=uuid4(), connection_id=memory.connection.id, channel="GMAIL", operation="SEND",
        status="SUCCEEDED", completed_at=datetime.now(timezone.utc), provider_ref="synthetic-provider",
        reviewed_payload={"message": {"subject": "Approved subject", "body_text": "Exact reviewed body",
            "to_recipients": ["reviewer@example.test"]}, "arbitrary_private_key": "SENSITIVE-AUDIT-DETAIL"},
        dependencies={"work": {"sources": [{"kind": "source", "id": note["id"]}],
            "facts": [{"version_id": version_id}], "records": [{"kind": "action", "id": action_id}]}}, request_key="approved-key")
    db_session.add(op)
    db_session.flush()
    assert client.patch("/api/source-items/" + note["id"], json={"expected_revision": 1, "title": "Later title", "content": "Changed"}).is_success
    feed = client.get("/api/workspace/activity?limit=50")
    assert feed.is_success, feed.text
    assert "Exact reviewed body" not in feed.text
    items = feed.json()["items"]
    reviewed_row = next(item for item in items if item["label"] == "Fact approved")
    assert reviewed_row["path"].endswith(f"proposal:{proposal.id}")
    assert {link["path"] for link in reviewed_row["links"]} == {
        f"/workspace/sources?item=source:{note['id']}&revision=1", f"/workspace/knowledge?memory=history&fact=version:{version_id}"}
    edit = next(item for item in items if item["label"] == "Note edited")
    assert edit["path"].endswith("&revision=2")
    action_row = next(item for item in items if item["path"] == f"/actions/{action_id}")
    assert {link["path"] for link in action_row["links"]} == {
        f"/workspace/actions?item=proposal:{generated['id']}", f"/workspace/sources?item=source:{note['id']}&revision=1"}
    assert {item["id"] for item in items if item.get("operation_id") == str(op.id)} == {f"result:{op.id}", f"dispatch:{op.id}"}
    detail_path = f"/api/workspace/activity/operations/{op.id}"
    receipt = client.get(detail_path)
    assert receipt.is_success and "SENSITIVE-AUDIT-DETAIL" not in receipt.text
    assert receipt.json()["fields"] == {"Recipients": ["reviewer@example.test"], "Subject": "Approved subject", "Body": "Exact reviewed body"}
    assert any(link["path"].endswith("version:" + version_id) for link in receipt.json()["links"])
    assert client.delete("/api/privacy/sources/source/" + note["id"]).is_success
    receipt = client.get(detail_path)
    assert receipt.is_success and receipt.json()["removed"] and not receipt.json()["links"]
    assert all(value not in receipt.text for value in ("Exact reviewed body", "Approved subject", "synthetic-provider", "approved-key"))
    after = client.get("/api/workspace/activity?limit=50")
    assert all(value not in after.text for value in ("UAT timeline", "Later title", "Approved subject"))
    assert any(row["title"] == "Evidence removed" for row in after.json()["items"])


def test_other_actors_receipts_hidden_and_manifest_links_rescoped(client, db_session, seeded_user):
    _login(client, seeded_user)
    user = seeded_user["user"]
    other = User(organization_id=user.organization_id, email="timeline-peer@example.test", full_name="Peer", password_hash="unused", role="MEMBER")
    db_session.add(other)
    db_session.flush()
    from app.core.models import SourceItem
    other_source = SourceItem(organization_id=user.organization_id, created_by=other.id, source_type="MANUAL",
                              title="Peer title", content="Peer content")
    db_session.add(other_source)
    db_session.flush()
    ops = [ExternalOperation(organization_id=user.organization_id, user_id=actor.id, target_id=uuid4(),
        connection_id=uuid4(), channel="CALENDAR", operation="DELETE", request_key=uuid4().hex,
        reviewed_payload={"event_id": "event", "before": {"summary": "Reviewed entry", "start": {"date": "2026-12-01"}},
                          "after": None}, dependencies={"sources": [{"kind": "source", "id": str(other_source.id)}]},
        status="UNCERTAIN", error_code="PROVIDER_TIMEOUT") for actor in [user, other]]
    db_session.add_all(ops)
    db_session.flush()
    assert client.get(f"/api/workspace/activity/operations/{ops[1].id}").status_code == 404
    own = client.get(f"/api/workspace/activity/operations/{ops[0].id}").json()
    assert own["fields"]["Before"]["all_day"] and own["fields"]["After"] is None
    assert not own["links"] and "Peer" not in str(own)
    events = client.get("/api/workspace/activity").json()["items"]
    assert [item["operation_id"] for item in events] == [str(ops[0].id)]
    assert events[0]["title"] == "Outcome unknown"
