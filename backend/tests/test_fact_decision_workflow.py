"""Named decisions through the selected-source and review HTTP routes."""
from uuid import uuid4

import pytest

from app.core.fact_models import FactEvidenceLink, FactProposal, FactVersion
from tests.test_fact_deadline_workflow import count, detail, resolve
from tests.test_fact_extraction_workflow import workflow
from tests.test_fact_resolution_workflow import PREFIX, review
from tests.test_fact_status_workflow import entries, extract, match, status_candidate
from tests.test_source_proposals import calendar_source


SUBJECT = "database storage"
FIRST = "Decision for database storage: Use PostgreSQL."
CHOICE = "Use PostgreSQL"
SECOND = "Decision for database storage: Use SQLite."


def decision_candidate(excerpt, *, subject=SUBJECT, choice=CHOICE, original=None, modality="ASSERTION"):
    return {
        "fact_type": "DECISION",
        "subject": subject,
        "value_choice": choice,
        "original_value": choice if original is None else original,
        "modality": modality,
        "evidence_text": excerpt,
        "source_context": "DIRECT",
    }


def test_decision_exact_evidence_and_explicit_version_replacement(workflow):
    w = workflow
    source_text = f"Engineering update. {FIRST}"
    _, batch = extract(w, source_text, decision_candidate(FIRST))
    decision, = entries(batch)
    assert decision["fact_type"] == "DECISION"
    assert decision["value_choice"] == CHOICE
    assert decision["outcome"] == "PROPOSED"
    start, end = (decision["span"][edge] for edge in ("start", "end"))
    assert source_text[start:end] == FIRST
    assert count(w, FactVersion) == 0

    current = match(w, decision, canonical_key=SUBJECT)
    assert current["identity"]["fact_type"] == "DECISION"
    assert current["proposal"]["value_json"] == {"choice": CHOICE}
    assert current["proposal"]["relationship"] == "NEW"
    assert current["can_approve"] and current["evidence"]["excerpt"] == FIRST
    approved = review(w, current)
    assert approved.status_code == 200, approved.text
    identity_id = current["identity"]["id"]

    _, repeated = extract(w, FIRST, decision_candidate(FIRST), received_day=2)
    same = match(w, entries(repeated)[0], identity_id=identity_id)
    assert same["proposal"]["relationship"] == "SAME" and same["can_approve"]
    assert review(w, same).status_code == 200
    assert count(w, FactVersion) == 1 and count(w, FactEvidenceLink) == 2

    _, changed = extract(w, SECOND, decision_candidate(SECOND, choice="Use SQLite"), received_day=3)
    conflict = match(w, entries(changed)[0], identity_id=identity_id)
    assert conflict["proposal"]["relationship"] == "CONFLICT"
    assert conflict["needs_resolution_reason"]
    assert conflict["current"]["value_json"] == {"choice": CHOICE}
    assert conflict["proposal"]["value_json"] == {"choice": "Use SQLite"}
    assert review(w, conflict).status_code == 409
    assert count(w, FactVersion) == 1
    replacement = review(w, conflict, resolution_reason="The later decision record selects SQLite.")
    assert replacement.status_code == 200, replacement.text

    history = w.client.get(PREFIX + f"/identities/{identity_id}/history").json()["items"]
    assert [(v["value_json"], v["status"]) for v in history] == [
        ({"choice": "Use SQLite"}, "CURRENT"), ({"choice": CHOICE}, "SUPERSEDED"),
    ]
    assert history[0]["predecessor_id"] == history[1]["id"]
    assert count(w, FactEvidenceLink) == 3
    current_rows = w.client.get(PREFIX + "/memory", params={"view": "current"}).json()["items"]
    assert len(current_rows) == 1 and current_rows[0]["value_choice"] == "Use SQLite"
    search = w.client.get("/api/workspace/search", params={"q": SUBJECT, "kind": "fact"})
    assert search.status_code == 200, search.text
    by_status = {row["status"]: row for row in search.json()["items"]}
    assert set(by_status) == {"CURRENT", "SUPERSEDED"}
    assert all(row["identity_id"] == identity_id for row in by_status.values())
    for version_status, choice in (("CURRENT", "Use SQLite"), ("SUPERSEDED", CHOICE)):
        assert "decision" in by_status[version_status]["title"].casefold()
        assert SUBJECT in by_status[version_status]["title"].casefold()
        assert by_status[version_status]["excerpt"].startswith(f"{choice} · ")


@pytest.mark.parametrize(("source", "excerpt", "candidate_fields"), [
    (FIRST, FIRST, {"subject": "deployment platform"}),
    (FIRST, FIRST, {"choice": "Use SQLite", "original": CHOICE}),
    ("We propose using PostgreSQL for database storage.", "We propose using PostgreSQL for database storage.",
     {"choice": "using PostgreSQL", "original": "using PostgreSQL"}),
    (f"If load tests pass, {FIRST}", FIRST, {}),
    (f"Pending approval:\n{FIRST}", FIRST, {}),
    (f"{FIRST[:-1]}?", FIRST[:-1], {}),
    ("For database storage, we have not decided to use PostgreSQL.",
     "For database storage, we have not decided to use PostgreSQL.",
     {"choice": "use PostgreSQL", "original": "use PostgreSQL"}),
    (f"Forwarded message\n> {FIRST}", FIRST, {}),
    (f"{FIRST[:-1]}; this is only a proposal.", FIRST[:-1], {}),
])
def test_only_explicit_choice_for_the_named_topic_can_be_proposed(workflow, source, excerpt, candidate_fields):
    w = workflow
    _, batch = extract(w, source, decision_candidate(excerpt, **candidate_fields))
    decision, = entries(batch)
    assert decision["fact_type"] == "DECISION"
    assert decision["outcome"] == "NEEDS_CLARIFICATION"
    assert decision["reason_codes"] and decision["proposal_id"] is None
    assert count(w, FactProposal) == count(w, FactVersion) == 0


@pytest.mark.parametrize(("statement", "choice"), [
    (FIRST, CHOICE),
    ("For database storage, we decided to use PostgreSQL.", "use PostgreSQL"),
])
def test_demo_extraction_uses_the_actual_decision_choice(workflow, statement, choice):
    w = workflow
    _, batch = extract(w, statement)
    decision, = entries(batch)
    assert decision["fact_type"] == "DECISION"
    assert decision["subject"].casefold() == SUBJECT
    assert decision["value_choice"] == choice
    assert decision["evidence_text"] == statement and decision["proposal_status"] == "PENDING"
    assert count(w, FactVersion) == 0


def test_decision_edit_must_recheck_the_text_and_its_topic(workflow):
    w = workflow
    different_topic = "Decision for cache storage: Use Redis."
    _, batch = extract(w, f"{FIRST} {different_topic}", decision_candidate(FIRST))
    staged = match(w, entries(batch)[0], canonical_key=SUBJECT)
    path = PREFIX + f"/proposals/{staged['proposal']['id']}"
    edit_request = {
        "expected_revision": staged["proposal"]["revision"],
        "value_choice": "Use Redis", "excerpt": different_topic, "request_key": uuid4().hex,
    }
    assert w.client.patch(path, json={**edit_request, "value_date": "2026-09-17"}).status_code == 422
    edit = w.client.patch(path, json=edit_request)
    if edit.status_code == 200:
        assert review(w, staged).status_code == 409
        updated = w.client.get(path).json()
        assert not updated["proposal"]["comparison_ready"]
        compared = w.client.post(path + "/compare", json={
            "expected_revision": updated["proposal"]["revision"], "expected_head_id": None,
            "expected_source_fingerprint": updated["evidence"]["source"]["source_fingerprint"],
            "request_key": uuid4().hex,
        })
        assert compared.status_code == 200, compared.text
        assert not compared.json()["can_approve"]
        assert review(w, compared.json(), resolution_reason="Choose this text.").status_code == 409
    else:
        assert edit.status_code in {409, 422}, edit.text
    assert count(w, FactVersion) == count(w, FactEvidenceLink) == 0


def test_decision_identity_cannot_reuse_status_or_move_choice_to_another_topic(workflow):
    w = workflow
    scope_status = "Database storage is in progress."
    _, batch = extract(w, f"{FIRST} {scope_status}", decision_candidate(FIRST),
        status_candidate(scope_status, subject=SUBJECT, value="IN_PROGRESS", original="in progress"))
    typed = {item["fact_type"]: item for item in entries(batch)}
    status = match(w, typed["PROJECT_STATUS"], canonical_key=SUBJECT)
    assert review(w, status).status_code == 200

    original = detail(w, typed["DECISION"])
    mismatch = resolve(w, original, identity_id=status["identity"]["id"])
    assert mismatch.status_code == 422, mismatch.text
    wrong_scope = resolve(w, original, canonical_key="cache storage")
    if wrong_scope.status_code == 200:
        assert not wrong_scope.json()["can_approve"]
        assert review(w, wrong_scope.json(), resolution_reason="Choose the wrong topic.").status_code == 409
    else:
        assert wrong_scope.status_code in {409, 422}, wrong_scope.text
    correct = match(w, typed["DECISION"], canonical_key=SUBJECT)
    assert correct["identity"]["id"] != status["identity"]["id"]
    assert review(w, correct).status_code == 200
    listed = w.client.get(PREFIX + "/identities", params={"project_id": w.project.id, "fact_type": "DECISION"})
    assert listed.status_code == 200, listed.text
    assert {item["fact_type"] for item in listed.json()["items"]} == {"DECISION"}
    assert count(w, FactVersion) == 2


def test_calendar_metadata_does_not_create_a_decision(workflow):
    w = workflow
    source = calendar_source(w.db, w.user)
    source.description = FIRST
    w.db.flush()
    w.provider.prepare_fact_bundle.side_effect = lambda text, title, context: {
        "summary": "Calendar opportunity", "key_points": [], "evidence_text": text,
        "facts": [decision_candidate(FIRST)],
    }
    result = w.request("calendar", source.id)
    assert result.status_code == 200, result.text
    decision, = entries(result.json())
    assert decision["outcome"] == "NEEDS_CLARIFICATION"
    assert decision["proposal_id"] is None and count(w, FactProposal) == 0


def test_decision_assessment_checks_saved_evidence_revision_before_approval(workflow):
    w = workflow
    source, batch = extract(w, FIRST, decision_candidate(FIRST))
    comparison = match(w, entries(batch)[0], canonical_key=SUBJECT)
    assert comparison["can_approve"]
    source.content = SECOND
    w.db.flush()
    assert review(w, comparison).status_code == 409
    assert count(w, FactVersion) == count(w, FactEvidenceLink) == 0
