"""Occurrence evidence in selected-source extraction and human approval."""
from uuid import UUID

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.fact_models import FactEvidenceLink, FactProposal, FactReview, FactVersion
from tests.test_fact_extraction_workflow import _output, workflow
from tests.test_fact_memory_service import memory
from tests.test_fact_resolution_service import approve, candidate, resolve


PLAIN = 'The UAT review is on 18 September 2026.'
WEEKLY = 'The weekly UAT review is on 18 September 2026.'
RELEASE = 'The Release 1 UAT review is on 18 September 2026.'
VALUE = '2026-09-18'


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def extract(w, source, passage, hint):
    _, message = w.email(source)
    w.provider.prepare_fact_bundle.return_value = _output(
        text=passage, occurrence=hint, previous_value_date=None, change_cue=None)
    response = w.request('email', message.id)
    assert response.status_code == 200, response.text
    (item,) = response.json()['fact_extraction']['candidates']
    assert count(w.db, FactVersion) == 0
    return item


@pytest.mark.parametrize('source,passage,hint', [
    (PLAIN, PLAIN, 'on'),
    ('The UAT review was rescheduled to 18 September 2026.',
     'The UAT review was rescheduled to 18 September 2026.', 'rescheduled'),
    ('Weekly engineering sync continues. ' + PLAIN, PLAIN, None),
    (PLAIN, PLAIN, None),
])
def test_single_meeting_keeps_date_candidate_without_unrelated_or_meaningless_hint(
        workflow, source, passage, hint):
    item = extract(workflow, source, passage, hint)
    assert item['occurrence'] is None
    assert item['outcome'] == 'PROPOSED'
    proposal = workflow.db.get(FactProposal, UUID(item['proposal_id']))
    assert proposal.status == 'PENDING'
    assert proposal.extraction_context['occurrence'] is None
    assert proposal.extraction_context['identity_unverified']


@pytest.mark.parametrize('source,passage,hint', [
    (WEEKLY, WEEKLY, 'on'),
    (WEEKLY, WEEKLY, None),
    ('Release 1 design review is complete. ' + WEEKLY, WEEKLY, 'Release 1'),
    ('Release 1 design review is complete; ' + WEEKLY, WEEKLY, 'Release 1'),
    ('Release 1 design review is complete; ' + WEEKLY,
     'Release 1 design review is complete; ' + WEEKLY, 'Release 1'),
])
def test_recurring_candidate_with_no_local_instance_needs_clarification(
        workflow, source, passage, hint):
    item = extract(workflow, source, passage, hint)
    assert item['occurrence'] is None
    assert item['outcome'] == 'NEEDS_CLARIFICATION'
    assert item['reason_codes']
    assert item['proposal_id'] is None
    assert count(workflow.db, FactProposal) == 0


def test_release_one_does_not_match_release_ten_prefix(workflow):
    source = 'The weekly Release 10 UAT review is on 18 September 2026.'
    item = extract(workflow, source, source, 'Release 1')
    assert (item['occurrence'] or '').casefold() != 'release 1'
    if item['proposal_id']:
        assert item['occurrence'].casefold() == 'release 10'
    else:
        assert item['outcome'] == 'NEEDS_CLARIFICATION'


def test_grounded_occurrence_can_proceed_to_explicit_identity_review(workflow):
    source = 'The weekly Release 1 UAT review is on 18 September 2026.'
    item = extract(workflow, source, source, 'release 1')
    assert item['outcome'] == 'PROPOSED'
    assert item['occurrence'].casefold() == 'release 1'
    proposal = workflow.db.get(FactProposal, UUID(item['proposal_id']))
    assert proposal.extraction_context['occurrence'].casefold() == 'release 1'
    assert proposal.extraction_context['identity_unverified'] and proposal.status == 'PENDING'


@pytest.mark.parametrize('excerpt', [RELEASE, 'UAT review is on 18 September 2026.'])
def test_wrong_selected_release_cannot_change_an_existing_current(memory, excerpt):
    m = memory
    old, _, _ = candidate(m, 'The Release 2 UAT review is on 17 September 2026.')
    current = approve(m, resolve(m, old, occurrence_key='release 2'))
    original, _, _ = candidate(m, RELEASE, VALUE, day=2, excerpt=excerpt, occurrence='Release 1')
    resolved = resolve(m, original, occurrence_key='release 2')
    assert resolved.relationship == 'UNCLEAR'
    assert not resolved.comparison_json['can_approve']
    with pytest.raises(HTTPException) as error:
        approve(m, resolved, resolution_reason='I selected release two.')
    assert error.value.status_code == 409
    version = m.db.get(FactVersion, current.result_version_id)
    assert version.status == 'CURRENT' and version.value_json['date'] == '2026-09-17'
    assert count(m.db, FactVersion) == count(m.db, FactReview) == count(m.db, FactEvidenceLink) == 1


def test_matching_release_can_still_be_approved(memory):
    m = memory
    original, _, _ = candidate(m, RELEASE, VALUE, occurrence='Release 1')
    resolved = resolve(m, original, occurrence_key='release 1')
    assert resolved.relationship == 'NEW'
    review = approve(m, resolved)
    version = m.db.get(FactVersion, review.result_version_id)
    assert version.status == 'CURRENT' and version.value_json['date'] == VALUE


def test_same_sentence_other_meeting_cannot_supply_occurrence(workflow):
    text = 'The weekly UAT review is on 18 September 2026 and Release 1 design review is complete.'
    item = extract(workflow, text, text, 'Release 1')
    assert item['occurrence'] is None
    assert item['outcome'] == 'NEEDS_CLARIFICATION'
    assert item['proposal_id'] is None


def test_same_trimmed_passage_at_multiple_occurrences_is_ambiguous(memory):
    m = memory
    excerpt = 'UAT review is on 18 September 2026.'
    original, _, _ = candidate(m, f'The Release 1 {excerpt} The Release 2 {excerpt}', VALUE, excerpt=excerpt)
    resolved = resolve(m, original, occurrence_key='release 1')
    assert resolved.relationship == 'UNCLEAR'
    assert not resolved.comparison_json['can_approve']


@pytest.mark.parametrize('selected', ['on', 'rescheduled', '2026-09-18'])
def test_filler_and_mutable_dates_cannot_become_occurrence_keys(memory, selected):
    m = memory
    original, _, _ = candidate(m, PLAIN, VALUE)
    resolved = resolve(m, original, occurrence_key=selected)
    assert resolved.relationship == 'UNCLEAR'
    with pytest.raises(HTTPException):
        approve(m, resolved, resolution_reason='A date does not identify this session.')
    assert count(m.db, FactVersion) == 0


def test_recurring_legacy_draft_requires_session_evidence_even_with_a_manual_label(memory):
    m = memory
    original, _, _ = candidate(m, WEEKLY, VALUE)
    resolved = resolve(m, original, occurrence_key='release 2')
    assert resolved.relationship == 'UNCLEAR'
    with pytest.raises(HTTPException):
        approve(m, resolved, resolution_reason='This session still needs supporting evidence.')
    assert count(m.db, FactVersion) == 0


def test_saved_comparison_for_wrong_release_cannot_publish_on_approval(memory):
    m = memory
    _, message = m.email(RELEASE)
    prepared = m.service.propose(project_id=m.project.id, canonical_key='UAT review',
        occurrence_key='release 2', source_kind='email', source_id=message.id,
        value_date=VALUE, excerpt='UAT review is on 18 September 2026.')
    prepared.relationship, prepared.comparison_ready = 'NEW', True
    m.db.flush()
    with pytest.raises(HTTPException) as error:
        approve(m, prepared)
    assert error.value.status_code == 409
    assert count(m.db, FactVersion) == count(m.db, FactReview) == count(m.db, FactEvidenceLink) == 0
