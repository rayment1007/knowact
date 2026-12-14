"""Personal current/history/source retrieval; no model or network calls."""
from uuid import uuid4

from app.core.models import BusinessEntity, ClassificationResult, User
from app.core.services.memory_retrieval import MemoryRetrieval, terms
from tests.test_fact_memory_service import memory, _approve


def reader(m):
    return MemoryRetrieval(m.db, m.user.organization_id, m.user.id)


def test_relevant_current_history_and_pending_claims_are_distinct(memory):
    m = memory
    first, _, _ = m.proposal("UAT review is on 17 September 2026.")
    _approve(m, first)
    second, _, _ = m.proposal("UAT review was rescheduled from 17 September 2026 to 18 September 2026.",
        value="2026-09-18", day=2, relationship="REVISION")
    _approve(m, second)
    conflict, _, _ = m.proposal("UAT review is on 20 September 2026.", value="2026-09-20", day=3, relationship="CONFLICT")
    current = reader(m).retrieve("What is the current UAT date?")
    assert [x.value_json["date"] for x in current.items] == ["2026-09-18"]
    assert current.items[0].state == "CURRENT" and current.warnings
    assert current.items[0].version_id == second.result_version_id
    assert current.items[0].source_fingerprint and current.items[0].evidence_id
    assert not reader(m).is_stale(current.manifest)
    historical = reader(m).retrieve("previous UAT date", mode="history")
    assert {x.state for x in historical.items} == {"CURRENT", "SUPERSEDED"}
    claims = reader(m).retrieve("What does the UAT email say?", mode="source")
    assert [x.proposal_id for x in claims.items] == [conflict.id]
    assert claims.items[0].state == "UNCONFIRMED"
    assert not reader(m).retrieve("zebra payment").items


def test_manifest_stales_on_new_current_pending_decision_source_edit_and_scope(memory):
    m = memory
    item, source, _ = m.proposal("UAT review is on 17 September 2026.")
    _approve(m, item)
    before = reader(m).retrieve("UAT")
    assert not reader(m).is_stale(before.manifest)
    source.content = "UAT review is on 19 September 2026."
    m.db.flush()
    assert reader(m).is_stale(before.manifest)
    assert MemoryRetrieval(m.db, m.user.organization_id, uuid4()).is_stale(before.manifest)


def test_permission_filtering_precedes_limit_and_redaction_never_leaks(memory):
    m = memory
    item, source, _ = m.proposal("UAT review is on 17 September 2026.")
    _approve(m, item)
    initial = reader(m).retrieve("UAT", limit=1)
    m.db.add(ClassificationResult(source_item_id=source.id, relevance="WORK_RELATED", business_category="OTHER",
        sensitivity="HIGHLY_SENSITIVE", confidence=1, reasons=[], evidence_spans=[], status="CONFIRMED"))
    m.db.flush()
    assert not reader(m).retrieve("UAT", limit=1).items
    assert reader(m).is_stale(initial.manifest)
    assert not MemoryRetrieval(m.db, m.user.organization_id, uuid4()).retrieve().items


def test_raw_removed_retained_evidence_is_current_but_purge_invalidates(memory):
    m = memory
    item, _, message = m.proposal("UAT review is on 17 September 2026.")
    _approve(m, item)
    from app.core.services.fact_lifecycle import mark_fact_sources_removed, purge_fact_origin
    from app.core.fact_models import FactEvidence, FactSourceSnapshot
    snapshot = m.db.get(FactSourceSnapshot, m.db.get(FactEvidence, item.evidence_id).snapshot_id)
    mark_fact_sources_removed(m.db, org_id=m.user.organization_id, owner_id=m.user.id, source_kind="email", source_ids=[message.id])
    m.db.flush()
    assert not reader(m).retrieve("UAT").items
    # Human history retention is not authorization to reuse content in AI.
    purge_fact_origin(m.db, org_id=m.user.organization_id, owner_id=m.user.id, snapshot_id=snapshot.id)
    m.db.flush()
    assert not reader(m).retrieve("UAT").items
    assert reader(m).is_stale({"contract_version": "old"})


def test_unknown_project_does_not_fall_back_to_every_project(memory):
    m = memory
    item, _, _ = m.proposal("UAT review is on 17 September 2026.")
    _approve(m, item)
    assert not reader(m).retrieve("UAT", project_id=uuid4()).items
    assert "current" not in terms("What is the current UAT date?")
