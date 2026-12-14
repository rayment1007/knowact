"""Real extraction, human approval and retrieval across effective/occurrence boundaries."""
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.core.fact_models import FactVersion
from app.core.services import fact_effective_period
from app.core.services.memory_retrieval import MemoryRetrieval
from app.modules.cwi.models import CalendarSource
from tests.test_cwi_calendar_routes import _connect_calendar, cwi_client, fake_calendar
from tests.test_fact_deadline_workflow import count
from tests.test_fact_extraction_workflow import workflow
from tests.test_fact_resolution_workflow import PREFIX, review
from tests.test_fact_status_workflow import COMPLETED, SUBJECT, entries, extract, match
from tests.test_fact_timestamp_workflow import candidate


def compare(w, detail):
    proposal = detail["proposal"]
    response = w.client.post(PREFIX + f"/proposals/{proposal['id']}/compare", json={
        "expected_revision": proposal["revision"], "expected_head_id": proposal["expected_head_id"],
        "expected_source_fingerprint": detail["evidence"]["source"]["source_fingerprint"],
        "request_key": uuid4().hex})
    assert response.status_code == 200, response.text
    return response.json()


def test_new_request_refreshes_old_extraction_but_retry_preserves_receipt(workflow, monkeypatch):
    from app.core.services import fact_extraction_service as extraction

    _, message = workflow.email(COMPLETED)
    with monkeypatch.context() as old_rules:
        old_rules.setattr(extraction, "EXTRACTOR_VERSION", "project-fact-v11")
        original = workflow.request("email", message.id, request_key="legacy-extraction")
        assert original.status_code == 200
    refreshed = workflow.request("email", message.id, request_key="current-extraction")
    assert refreshed.status_code == 200 and refreshed.json()["id"] != original.json()["id"]
    replay = workflow.request("email", message.id, request_key="legacy-extraction")
    assert replay.status_code == 200 and replay.json()["id"] == original.json()["id"]
    assert workflow.provider.prepare_fact_bundle.call_count == 2


def test_same_status_with_extended_period_requires_a_reason_and_preserves_the_old_version(workflow, monkeypatch):
    w = workflow
    monkeypatch.setattr(fact_effective_period, "utc_now", lambda: "2030-01-02T12:00:00Z")

    def claim(until_day, received_day):
        source = f"Effective from 2030-01-01T00:00Z until 2030-01-{until_day}T00:00Z:\n" + COMPLETED
        _, bundle = extract(w, source, received_day=received_day)
        return entries(bundle)[0]

    first = match(w, claim("03", 1), canonical_key=SUBJECT)
    assert review(w, first).status_code == 200
    identity_id = first["identity"]["id"]
    change = match(w, claim("07", 2), identity_id=identity_id)
    assert change["proposal"]["relationship"] == "CONFLICT"
    assert change["proposal"]["comparison_json"]["reason_codes"] == ["DIFFERENT_EFFECTIVE_PERIOD"]
    assert change["needs_resolution_reason"] and review(w, change).status_code == 409
    history_path = PREFIX + f"/identities/{identity_id}/history"
    assert w.client.get(history_path).json()["total"] == 1
    assert review(w, change, resolution_reason="The newer notice extends the same status.").status_code == 200
    new, old = w.client.get(history_path).json()["items"]
    assert new["predecessor_id"] == old["id"] and old["status"] == "SUPERSEDED"
    assert new["value_json"]["status"] == old["value_json"]["status"] == "COMPLETED"
    assert new["value_json"]["effective_until"] == "2030-01-07T00:00:00Z"
    assert old["value_json"]["effective_until"] == "2030-01-03T00:00:00Z"


def test_future_window_requires_fresh_approval_then_expires_without_destroying_history(workflow, monkeypatch):
    w = workflow
    now = "2030-01-01T23:59:59Z"
    monkeypatch.setattr(fact_effective_period, "utc_now", lambda: now)
    source = "Effective from 2030-01-02T08:00:00+08:00 until 2030-01-04T08:00:00+08:00:\n\n" + COMPLETED
    _, bundle = extract(w, source)
    item, = entries(bundle)
    pending = match(w, item, canonical_key=SUBJECT)
    assert pending["proposal"]["value_json"] == {"status": "COMPLETED",
        "effective_from": "2030-01-02T00:00:00Z", "effective_until": "2030-01-04T00:00:00Z"}
    assert pending["proposal"]["comparison_json"]["reason_codes"] == ["NOT_YET_EFFECTIVE"]
    assert review(w, pending, resolution_reason="Recorded early").status_code == 409
    assert count(w, FactVersion) == 0

    now = "2030-01-02T00:00:00Z"
    opened = w.client.get(PREFIX + f"/proposals/{pending['proposal']['id']}").json()
    assert not opened["can_approve"] and not opened["proposal"]["comparison_ready"]
    assert review(w, pending).status_code == 409
    current = compare(w, pending)
    assert current["can_approve"] and current["proposal"]["relationship"] == "NEW"
    assert count(w, FactVersion) == 0
    assert review(w, current).status_code == 200
    assert w.client.get(PREFIX + "/counts").json()["next_expiry"] == "2030-01-04T00:00:00Z"
    identity_id = current["identity"]["id"]
    retrieval = MemoryRetrieval(w.db, w.user.organization_id, w.user.id)
    active = retrieval.retrieve(project_id=w.project.id)
    assert [item.state for item in active.items] == ["CURRENT"]

    # An independently compared corroboration remains unapproved through expiry.
    _, second_bundle = extract(w, source, received_day=2)
    same = match(w, entries(second_bundle)[0], identity_id=identity_id)
    assert same["can_approve"] and same["proposal"]["relationship"] == "SAME"
    now = "2030-01-04T00:00:00Z"
    opened = w.client.get(PREFIX + f"/proposals/{same['proposal']['id']}").json()
    assert not opened["can_approve"] and not opened["proposal"]["comparison_ready"]
    assert review(w, same).status_code == 409
    assert compare(w, same)["proposal"]["comparison_json"]["reason_codes"] == ["EFFECTIVE_PERIOD_EXPIRED"]
    assert w.client.get(PREFIX + f"/identities/{identity_id}/current").json() == {"current": None}
    assert w.client.get(PREFIX + "/counts").json()["current"] == 0
    assert "next_expiry" not in w.client.get(PREFIX + "/counts").json()
    assert w.client.get(PREFIX + "/memory", params={"view": "current"}).json()["total"] == 0
    history = w.client.get(PREFIX + f"/identities/{identity_id}/history").json()["items"]
    assert len(history) == 1 and history[0]["status"] == "EXPIRED"
    assert retrieval.retrieve(project_id=w.project.id).items == []
    assert retrieval.is_stale(active.manifest)
    assert [item.state for item in retrieval.retrieve(project_id=w.project.id, mode="history").items] == ["EXPIRED"]
    results = w.client.get("/api/workspace/search", params={"q": SUBJECT, "kind": "fact"}).json()["items"]
    assert [row["status"] for row in results if row.get("version_id")] == ["EXPIRED"]


@pytest.mark.parametrize("source", [
    COMPLETED + "\n\nThis change takes effect tomorrow.",
    COMPLETED + "\n\nEffective from 2099-01-01T00:00Z:\n" + COMPLETED,
])
def test_shortened_or_repeated_evidence_cannot_drop_an_effective_qualifier(workflow, source):
    _, bundle = extract(workflow, source)
    item = entries(bundle)[0]
    proposal = match(workflow, item, canonical_key=SUBJECT)
    assert proposal["proposal"]["comparison_json"]["reason_codes"] == ["EFFECTIVE_TIME_UNSUPPORTED"]
    assert not proposal["can_approve"] and review(workflow, proposal, resolution_reason="Override").status_code == 409
    assert count(workflow, FactVersion) == 0


def test_synced_calendar_occurrences_survive_rescheduling_but_cannot_cross_match(
        workflow, cwi_client, fake_calendar, monkeypatch):
    w = workflow
    settings = cwi_client.app.dependency_overrides[get_settings]()
    monkeypatch.setattr(settings, "fact_memory_enabled", True)
    monkeypatch.setattr(settings, "mode", "DEVELOPMENT")
    connection = _connect_calendar(cwi_client)
    events = [{"id": event_id, "recurringEventId": "same-series", "summary": "UAT review",
               "description": "The new reporting policy takes effect tomorrow.",
               "start": {"date": "2030-01-12"}, "end": {"date": "2030-01-13"}}
              for event_id in ("first-instance", "second-instance")]
    fake_calendar.source_events = events
    assert cwi_client.post(f"/api/calendar/{connection}/sync-now").status_code == 200
    rows = list(w.db.scalars(select(CalendarSource).order_by(CalendarSource.google_event_id)))
    assert len(rows) == 2 and all(row.is_recurring_instance for row in rows)

    def extract_event(row):
        response = w.request("calendar", row.id)
        assert response.status_code == 200, response.text
        return candidate(response.json())

    first, second = map(extract_event, rows)
    assert first["value_date"] == second["value_date"] == "2030-01-12"
    assert first["occurrence"] and second["occurrence"] and first["occurrence"] != second["occurrence"]
    one = match(w, first, canonical_key="UAT review", occurrence_key=first["occurrence"])
    assert one["can_approve"], one["proposal"]["comparison_json"]
    assert review(w, one).status_code == 200
    wrong = match(w, second, identity_id=one["identity"]["id"])
    assert wrong["proposal"]["comparison_json"]["reason_codes"] == ["OCCURRENCE_NOT_GROUNDED"]
    assert review(w, wrong).status_code == 409
    two = match(w, second, canonical_key="UAT review", occurrence_key=second["occurrence"])
    assert two["can_approve"] and review(w, two).status_code == 200

    events[0]["start"]["date"], events[0]["end"]["date"] = "2030-01-16", "2030-01-17"
    assert cwi_client.post(f"/api/calendar/{connection}/sync-now").status_code == 200
    moved = extract_event(rows[0])
    assert moved["occurrence"] == first["occurrence"] and moved["value_date"] == "2030-01-16"
    rescheduled = match(w, moved, identity_id=one["identity"]["id"])
    assert rescheduled["proposal"]["relationship"] == "UNCLEAR" and rescheduled["needs_resolution_reason"]
    assert review(w, rescheduled, resolution_reason="Checked the updated Calendar occurrence.").status_code == 200
    for result, expected in ((one, "2030-01-16"), (two, "2030-01-12")):
        current = w.client.get(PREFIX + f"/identities/{result['identity']['id']}/current").json()["current"]
        assert current["value_json"]["date"] == expected
    _, ordinary_mail = extract(w, "UAT review is on 17 September 2026.")
    ungrounded = match(w, entries(ordinary_mail)[0], identity_id=one["identity"]["id"])
    assert ungrounded["proposal"]["comparison_json"]["reason_codes"] == ["OCCURRENCE_NOT_GROUNDED"]
    assert fake_calendar.create_calls == fake_calendar.delete_calls == 0
