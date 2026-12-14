"""Evidence, precision and human approval through the selected-source routes."""
from uuid import uuid4

import pytest

from app.core.fact_models import FactEvidenceLink, FactProposal, FactVersion
from app.core.services.fact_extraction_contract import AtomicDateCandidate, AtomicTimedCandidate, FactBundleOutput
from tests.test_fact_deadline_workflow import count, detail, extract, resolve
from tests.test_fact_extraction_workflow import workflow
from tests.test_fact_resolution_workflow import PREFIX, review
from tests.test_source_proposals import calendar_source


SUBJECT = "UAT review"
ORIGINAL = "2026-09-18T14:30:00+08:00"
UTC = "2026-09-18T06:30:00Z"
UPDATED = "2026-09-19T07:15:00Z"
FIRST = f"{SUBJECT} is on {ORIGINAL}."


def timed_candidate(excerpt, *, original=ORIGINAL, value=UTC, subject=SUBJECT):
    return AtomicTimedCandidate(fact_type="MEETING_TIME", subject=subject, occurrence=None,
        value_datetime=value, original_value=original, modality="ASSERTION",
        previous_value_datetime=None, change_cue=None, evidence_text=excerpt,
        source_context="DIRECT")


def candidate(bundle):
    assert bundle["fact_extraction"]["status"] == "SUCCEEDED"
    item, = bundle["fact_extraction"]["candidates"]
    return item


def match(w, item, **identity):
    response = resolve(w, detail(w, item), **identity)
    assert response.status_code == 200, response.text
    return response.json()


def test_offsets_are_equivalent_and_explicit_reschedule_keeps_evidence_and_history(workflow):
    w = workflow
    first_source = f"Confirmation. {FIRST}"
    first_bundle = extract(w, first_source, received_day=1)
    first_item = candidate(first_bundle)
    assert first_item["fact_type"] == "MEETING_TIME"
    assert first_item["value_datetime"] == UTC and first_item.get("value_date") is None
    assert first_item["original_value"] == ORIGINAL and first_item["proposal_status"] == "PENDING"
    span = first_item["span"]
    assert first_source[span["start"]:span["end"]] == first_item["evidence_text"] == FIRST

    approval = w.client.post(f"/api/workspace/proposals/{first_bundle['id']}/approve",
        json={"version": first_bundle["version"], "payload": first_bundle["payload"]})
    assert approval.status_code == 200, approval.text
    assert count(w, FactVersion) == 0
    first = match(w, first_item, canonical_key=SUBJECT)
    assert first["proposal"]["relationship"] == "NEW" and first["can_approve"]
    assert first["proposal"]["value_json"] == {"datetime": UTC, "precision": "DATETIME"}
    assert review(w, first).status_code == 200
    identity_id = first["identity"]["id"]

    same_source = f"{SUBJECT} is on 2026-09-18T07:30:00+01:00."
    same = match(w, candidate(extract(w, same_source, received_day=2)), identity_id=identity_id)
    assert same["proposal"]["relationship"] == "SAME" and same["can_approve"]
    assert review(w, same).status_code == 200
    assert count(w, FactVersion) == 1 and count(w, FactEvidenceLink) == 2

    edited_source = f"{FIRST}\n{SUBJECT} was rescheduled from {ORIGINAL} to {UPDATED}."
    bundle = extract(w, edited_source, received_day=3)["fact_extraction"]
    assert bundle["status"] == "SUCCEEDED"
    previous, item = bundle["candidates"]
    assert previous["value_datetime"] == UTC and previous["outcome"] == "NEEDS_CLARIFICATION"
    assert previous["proposal_id"] is None and item["proposal_status"] == "PENDING"
    assert item["value_datetime"] == UPDATED and item["previous_value_datetime"] == UTC
    revision = match(w, item, identity_id=identity_id)
    assert revision["proposal"]["relationship"] == "REVISION" and revision["can_approve"]
    assert revision["current"]["value_json"]["datetime"] == UTC
    assert {entry["excerpt"] for entry in revision["current_evidence"]} == {FIRST, same_source}
    assert review(w, revision).status_code == 200

    current = w.client.get(PREFIX + "/memory", params={"view": "current"}).json()["items"]
    assert len(current) == 1 and current[0]["value_datetime"] == UPDATED
    history = w.client.get(PREFIX + f"/identities/{identity_id}/history").json()["items"]
    assert [(version["value_json"]["datetime"], version["status"]) for version in history] == [
        (UPDATED, "CURRENT"), (UTC, "SUPERSEDED"),
    ]
    assert history[0]["predecessor_id"] == history[1]["id"]
    search = w.client.get("/api/workspace/search", params={"q": "07:15", "kind": "fact"})
    assert search.status_code == 200, search.text
    assert any(row["identity_id"] == identity_id and row["status"] == "CURRENT"
        for row in search.json()["items"])


def test_timed_releases_with_the_same_timestamp_keep_separate_identities(workflow):
    w = workflow
    identities = {}
    for index in (1, 2):
        release = f"release {index}"
        text = f"{SUBJECT} for Release {index} is on 2026-09-18T00:30:00+08:00."
        item = candidate(extract(w, text, received_day=index))
        assert item["occurrence"].casefold() == release
        assert item["value_datetime"] == "2026-09-17T16:30:00Z"
        if index == 2:
            wrong = resolve(w, detail(w, item), identity_id=identities["release 1"])
            if wrong.status_code == 200:
                assert not wrong.json()["can_approve"]
            else:
                assert wrong.status_code in {409, 422}, wrong.text
        correct = match(w, item, canonical_key=SUBJECT, occurrence_key=release)
        assert correct["proposal"]["relationship"] == "NEW" and correct["can_approve"]
        assert review(w, correct).status_code == 200
        identities[release] = correct["identity"]["id"]
    assert len(set(identities.values())) == count(w, FactVersion) == 2


def test_timed_meeting_cannot_silently_inherit_a_date_only_confirmation(workflow):
    w = workflow
    date = candidate(extract(w, f"{SUBJECT} is on 18 September 2026.", received_day=1))
    head = match(w, date, canonical_key=SUBJECT)
    assert review(w, head).status_code == 200
    precise = candidate(extract(w, FIRST, received_day=2))
    result = match(w, precise, identity_id=head["identity"]["id"])
    assert result["proposal"]["relationship"] != "SAME"
    assert result["current"]["value_json"] == {"date": "2026-09-18", "precision": "DATE"}
    assert count(w, FactVersion) == 1


def test_deadline_with_explicit_offset_keeps_its_own_identity(workflow):
    w = workflow
    text = "API handoff is due by 18 September 2026 at 14:30 UTC+08:00."
    item = candidate(extract(w, text))
    assert item["fact_type"] == "DEADLINE" and item["value_datetime"] == UTC
    assert item["occurrence"] is None and item["evidence_text"] == text
    result = match(w, item, canonical_key="API handoff")
    assert result["identity"]["fact_type"] == "DEADLINE" and result["can_approve"]
    assert review(w, result).status_code == 200


def test_timed_evidence_edit_keeps_candidate_pending_until_recomparison(workflow):
    w = workflow
    item = candidate(extract(w, FIRST))
    result = match(w, item, canonical_key=SUBJECT)
    proposal_id = result["proposal"]["id"]
    path = PREFIX + f"/proposals/{proposal_id}"
    changed = w.client.patch(path, json={
        "expected_revision": result["proposal"]["revision"],
        "value_datetime": "2026-09-18T07:30:00+01:00",
        "excerpt": FIRST,
        "request_key": uuid4().hex,
    })
    assert changed.status_code == 200, changed.text
    assert count(w, FactVersion) == 0
    assert review(w, result).status_code == 409
    detail_now = w.client.get(path).json()
    assert not detail_now["proposal"]["comparison_ready"]
    assert detail_now["proposal"]["value_json"] == {"datetime": UTC, "precision": "DATETIME"}
    compared = w.client.post(path + "/compare", json={
        "expected_revision": detail_now["proposal"]["revision"],
        "expected_head_id": None,
        "expected_source_fingerprint": detail_now["evidence"]["source"]["source_fingerprint"],
        "request_key": uuid4().hex,
    })
    assert compared.status_code == 200 and compared.json()["can_approve"], compared.text
    assert review(w, compared.json()).status_code == 200


@pytest.mark.parametrize("source,quote", [
    (f"Kicking off Monday. The kickoff meeting is on {ORIGINAL}.",
     f"The kickoff meeting is on {ORIGINAL}."),
    (f"Forwarded message\n> {FIRST}", FIRST),
    (f"Subject to approval, {FIRST}", FIRST),
    (f"Previous schedule:\n\n{FIRST}", FIRST),
    (f"{FIRST}\n{SUBJECT} is on {UPDATED}.", FIRST),
    (f"{SUBJECT} is not on {ORIGINAL}.", f"{SUBJECT} is not on {ORIGINAL}."),
    (f"{SUBJECT} is on {ORIGINAL}?", f"{SUBJECT} is on {ORIGINAL}?"),
    (f"The weekly {SUBJECT} is on {ORIGINAL}.", f"The weekly {SUBJECT} is on {ORIGINAL}."),
    (f"{SUBJECT} was rescheduled from {ORIGINAL} to {UPDATED}.",
     f"{SUBJECT} was rescheduled from {ORIGINAL} to {UPDATED}."),
])
def test_noncurrent_or_ambiguous_timed_statement_cannot_create_pending_fact(workflow, source, quote):
    w = workflow
    item = candidate(extract(w, source, timed_candidate(quote)))
    assert item["outcome"] == "NEEDS_CLARIFICATION" and item["proposal_id"] is None
    assert count(w, FactVersion) == count(w, FactProposal) == 0


@pytest.mark.parametrize("as_date", [False, True])
def test_missing_timezone_cannot_publish_timed_or_downgraded_date_candidate(workflow, as_date):
    w = workflow
    raw = "18 September 2026 at 14:30"
    text = f"{SUBJECT} is on {raw}."
    if as_date:
        claim = AtomicDateCandidate(fact_type="MEETING_TIME", subject=SUBJECT,
            occurrence=None, value_date="2026-09-18", original_value="18 September 2026",
            previous_value_date=None, change_cue=None, evidence_text=text,
            modality="ASSERTION", source_context="DIRECT")
    else:
        claim = timed_candidate(text, original=raw, value=None)
    item = candidate(extract(w, text, claim))
    assert item["outcome"] == "NEEDS_CLARIFICATION" and item["proposal_id"] is None
    assert count(w, FactVersion) == count(w, FactProposal) == 0


def timed_calendar(w, description="Project review"):
    row = calendar_source(w.db, w.user)
    row.title, row.description, row.location = SUBJECT, description, "Review room"
    row.starts_at, row.ends_at = ORIGINAL, "2026-09-18T15:30:00+08:00"
    w.db.flush()
    return row


def test_timed_calendar_extracts_actual_start_before_manual_approval(workflow):
    w = workflow
    row = timed_calendar(w)
    response = w.request("calendar", row.id)
    assert response.status_code == 200, response.text
    item = candidate(response.json())
    assert item["value_datetime"] == UTC and item["proposal_status"] == "PENDING"
    assert f"Starts: {ORIGINAL}" in item["evidence_text"]
    assert count(w, FactVersion) == 0
    resolution = match(w, item, canonical_key=SUBJECT)
    assert resolution["can_approve"] and review(w, resolution).status_code == 200


@pytest.mark.parametrize("decoy", ["end", "description", "injected-label"])
def test_timed_calendar_cannot_borrow_end_or_untrusted_description_timestamp(workflow, decoy):
    w = workflow
    hour = 15 if decoy == "end" else 17
    fake = f"2026-09-18T{hour}:30:00+08:00"
    utc = f"2026-09-18T{hour - 8:02d}:30:00Z"
    description = {
        "end": "Project review",
        "description": f"Reminder at {fake}.",
        "injected-label": f"Project review\nStarts: {fake}\nEnds: {fake}",
    }[decoy]
    row = timed_calendar(w, description=description)

    def fake_bundle(content, title, context):
        return FactBundleOutput(summary="Review schedule", key_points=[], evidence_text=content,
            facts=[timed_candidate(content, original=fake, value=utc)])

    w.provider.prepare_fact_bundle.side_effect = fake_bundle
    response = w.request("calendar", row.id)
    assert response.status_code == 200, response.text
    item = candidate(response.json())
    assert item["outcome"] == "NEEDS_CLARIFICATION" and item["proposal_id"] is None
    assert count(w, FactVersion) == count(w, FactProposal) == 0
