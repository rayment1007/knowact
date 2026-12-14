"""Exercise the optional, read-only advice HTTP endpoint with its built-in mock provider."""
import argparse
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
from time import perf_counter_ns
from uuid import uuid4

import run_rules_v1 as rules


def lock(backend):
    extra = ['app/core/routers/fact_memory.py', 'app/core/services/ai_provider.py', 'app/dependencies.py',
             'app/modules/cwi/models.py', 'app/modules/cwi/services/workspace_sources.py']
    return dict(harness_sha256=rules.digest(Path(__file__)), rule_dependencies=rules.lock(backend),
                advice_dependencies={name: rules.digest(backend / name) for name in extra})


def record_source(db, user, kind, title, text, authored):
    from app.core.models import SourceItem
    from app.core.services.fact_sources import read_fact_source
    from app.modules.cwi.models import CalendarSource, DocumentAsset, DocumentChunk, EmailMessageRecord, IntegrationConnection

    org = user.organization_id
    def store(item):
        db.add(item)
        db.flush()
        return item
    if kind in {'source', 'email'}:
        item = store(SourceItem(organization_id=org, created_by=user.id, source_type='MANUAL',
                                title=title or 'Corpus source', content=text))
    if kind in {'calendar', 'email'}:
        connection = store(IntegrationConnection(organization_id=org, user_id=user.id, provider='GOOGLE',
            service='GOOGLE_CALENDAR' if kind == 'calendar' else 'GMAIL', external_account_id=uuid4().hex,
            account_email=user.email, access_token_encrypted=b'local-demo-only', status='CONNECTED'))
        if kind == 'email':
            if authored is None:
                raise ValueError('Corpus email requires a received time')
            item = store(EmailMessageRecord(organization_id=org, integration_connection_id=connection.id,
                source_item_id=item.id, gmail_message_id=uuid4().hex, gmail_thread_id='thread',
                sender='fixture@example.test', subject=title or 'Corpus email', content_hash=hashlib.sha256(text.encode()).hexdigest(),
                received_at=rules.moment(authored)))
        else:
            fields = {k: v.lstrip(' ') for line in text.splitlines() for k, _, v in [line.partition(':')]}
            item = store(CalendarSource(organization_id=org, integration_connection_id=connection.id,
                google_event_id=uuid4().hex, title=fields['Event'], description=fields['Description'],
                location=fields['Location'], starts_at=fields['Starts'], ends_at=fields['Ends']))
    elif kind == 'file':
        item = store(DocumentAsset(organization_id=org, uploaded_by=user.id, filename=title or 'Corpus.txt',
            mime_type='text/plain', storage_key=uuid4().hex, checksum=hashlib.sha256(text.encode()).hexdigest(),
            processing_status='INDEXED'))
        store(DocumentChunk(organization_id=org, document_asset_id=item.id, chunk_index=0, text=text))
    source = read_fact_source(db, user, kind, item.id, lock=False)
    if source.text != text:
        raise ValueError('Persistence changed the frozen input text')
    return source


def bind(db, snapshot, evidence, source, passage):
    snapshot.source_id, snapshot.source_kind = source.source_id, source.kind
    snapshot.origin_key, snapshot.source_fingerprint = source.origin_key, source.fingerprint
    snapshot.source_time = source.source_time
    evidence.excerpt, evidence.excerpt_hash = passage, hashlib.sha256(passage.encode()).hexdigest()
    db.flush()


def state(db):
    from sqlalchemy import func, select
    from app.core.fact_models import FactEvidenceLink, FactProposal, FactReview, FactVersion
    counts = [db.scalar(select(func.count()).select_from(m)) for m in (FactVersion, FactReview, FactEvidenceLink)]
    versions = list(db.execute(select(FactVersion.id, FactVersion.value_json, FactVersion.status)))
    proposals = list(db.execute(select(FactProposal.id, FactProposal.status, FactProposal.revision, FactProposal.relationship)))
    return counts, versions, proposals


def predict(client, app, test_db, engine, data):
    from fastapi import HTTPException
    from sqlalchemy import select
    from app.core.fact_models import FactEvidence, FactEvidenceLink, FactProposal, FactResolution, FactSourceSnapshot
    from app.database import get_db
    from app.dependencies import get_current_user
    with contextmanager(test_db.db_session.__wrapped__)(engine) as db:
        user = test_db.seeded_user.__wrapped__(db)['user']
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_db] = lambda: db
        measured = None
        rule = 'ABSTAIN'
        try:
            service, (proposal, head, _, evidence, snapshot) = rules.setup(db, data, user)
            current = record_source(db, user, data['source_kind'], data['title'], data['text'], data['source_time'])
            bind(db, snapshot, evidence, current, data['evidence'])
            if head:
                linked = db.scalar(select(FactEvidenceLink).where(FactEvidenceLink.version_id == head.id))
                prior = db.get(FactEvidence, linked.evidence_id)
                old_snapshot = db.get(FactSourceSnapshot, prior.snapshot_id)
                # Corpus specifies the accepted value and its authored time but not its original passage.
                previous = f"Previously accepted for {data['reference_identity']}: {json.dumps(data['accepted_before'], ensure_ascii=False)}."
                old = record_source(db, user, 'email' if data['accepted_source_time'] else 'source',
                                    'Prior accepted evidence fixture', previous, data['accepted_source_time'])
                bind(db, old_snapshot, prior, old, previous)
            # An unresolved input cannot acquire synthetic resolution lineage just to obtain advice.
            if data['candidate_identity_verified']:
                original = FactProposal(organization_id=user.organization_id, workspace_owner_id=user.id,
                    identity_id=proposal.identity_id, evidence_id=evidence.id, revision=1, value_json=proposal.value_json,
                    comparison_ready=False, relationship='UNCLEAR', status='PENDING', extraction_context={'identity_unverified': True})
                db.add(original)
                db.flush()
                db.add(FactResolution(organization_id=user.organization_id, workspace_owner_id=user.id,
                    candidate_id=original.id, candidate_revision=1, resolved_proposal_id=proposal.id, request_key=uuid4().hex,
                    request_hash=hashlib.sha256(original.id.bytes).hexdigest(), active=True))
                db.flush()
                service._prepare(proposal, head, current, evidence, snapshot)
                rule = proposal.relationship
            else:
                rule = service.assess(proposal, head, current, evidence, snapshot)['relationship']
            before = state(db)
            payload = {'expected_revision': proposal.revision, 'expected_head_id': str(head.id) if head else None,
                       'expected_source_fingerprint': snapshot.source_fingerprint}
            start = perf_counter_ns()
            response = client.post(f'/api/dev/fact-memory/proposals/{proposal.id}/advice', json=payload)
            measured = (perf_counter_ns() - start) / 1_000_000
            if state(db) != before:
                raise AssertionError('Advice mutated the stored fact or review state')
            body = response.json()
            result = {'status': response.status_code, 'rule': rule, 'prediction': 'ABSTAIN',
                      'elapsed_ms': round(measured, 6), 'reason': body.get('detail'),
                      'source_time_available': current.source_time is not None, 'had_head': bool(head)}
            if response.status_code == 200:
                if body['provider'] != 'mock' or body['rule_relationship'] != rule or not body['citations']:
                    raise AssertionError('Unexpected provider, missing evidence, or changed rule relationship')
                result.update(prediction=body['relationship'], reason=body['reason'], citations=len(body['citations']))
            return result
        except HTTPException as exc:
            return {'status': None, 'rule': rule, 'prediction': 'ABSTAIN', 'elapsed_ms': None,
                    'reason': f'Input rejected before advice: {exc.status_code} {exc.detail}'}
        finally:
            app.dependency_overrides.pop(get_current_user, None)
            app.dependency_overrides.pop(get_db, None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', type=Path, default=rules.HERE.parents[1])
    parser.add_argument('--freeze', action='store_true')
    parser.add_argument('--lock', type=Path, default=rules.HERE / 'mock-advice-lock-v1.json')
    parser.add_argument('--corpus', type=Path)
    parser.add_argument('--expect-sha256')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    current = lock(args.backend.resolve())
    if args.freeze:
        if args.lock.exists():
            parser.error('Lock already exists')
        rules.encode(args.lock, current)
        return
    if not args.report or not args.corpus or not args.expect_sha256:
        parser.error('Specify --report, --corpus and --expect-sha256')
    if current != json.loads(args.lock.read_text(encoding='utf-8')):
        parser.error('Source differs from code lock')
    raw = args.corpus.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.expect_sha256.lower():
        parser.error('Unexpected corpus digest')
    records = [json.loads(line) for line in raw.decode('utf-8-sig').splitlines() if line.strip()]
    eligible = [r for r in records if r['case_kind'] == 'comparison']
    test_db = rules.runtime(args.backend.resolve())
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.config import Settings, get_settings
    from app.core.routers.fact_memory import router
    from app.core.services.fact_resolution_service import RULE_VERSION
    app = FastAPI()
    app.include_router(router, prefix='/api')
    settings = Settings(_env_file=None, mode='DEVELOPMENT', fact_memory_enabled=True, ai_provider='mock')
    app.dependency_overrides[get_settings] = lambda: settings
    observations = []
    with TestClient(app) as client, contextmanager(test_db.engine.__wrapped__)() as engine:
        warmup = dict(source_kind='source', title='Sample', text='The example deadline is 2026-11-25.',
                      evidence='The example deadline is 2026-11-25.', source_time=None, accepted_source_time=None,
                      fact_type='DEADLINE', candidate_value='2026-11-25', candidate_project='Sample',
                      candidate_identity='example', reference_project='Sample', reference_identity='example',
                      candidate_identity_verified=True, accepted_before=None)
        if predict(client, app, test_db, engine, warmup)['status'] != 200:
            raise AssertionError('Advice endpoint failed warmup')
        started = perf_counter_ns()
        for row in eligible:
            data = {k: row[k] for k in rules.INPUTS}
            data.update({k: row.get(k) for k in rules.OPTIONAL_INPUTS})
            observations.append({'id': row['id'], **predict(client, app, test_db, engine, data)})
        wall_ms = round((perf_counter_ns() - started) / 1_000_000, 3)
    labels = {r['id']: r['relationship'] for r in eligible}
    for obs in observations:
        obs['gold'] = labels[obs['id']]
    scored = rules.metrics(observations)
    del scored['timing_ms']
    success = [r for r in observations if r['status'] == 200]
    paired_rules = rules.metrics([{**r, 'prediction': r['rule']} for r in observations])
    del paired_rules['timing_ms']
    elapsed = [r['elapsed_ms'] for r in observations if r['elapsed_ms'] is not None]
    report = dict(corpus=args.corpus.name, corpus_sha256=args.expect_sha256.lower(), code_lock_sha256=rules.digest(args.lock),
        rule_version=RULE_VERSION, provider='built-in MockAIProvider', paid_requests=0, provider_cost_usd=0, retries=0,
        case_kinds=dict(Counter(row['case_kind'] for row in records)), received_http_status=dict(Counter(str(r['status']) for r in observations)),
        case_count=len(observations), successful_mock_advice=len(success), rule_advice_disagreements=sum(r['rule'] != r['prediction'] for r in success),
        two_passage_responses=sum(r['citations'] == 2 for r in success), measured_wall_ms=wall_ms,
        http_timing_ms=dict(sample_count=len(elapsed), p50=rules.quantile(elapsed,.50), p95=rules.quantile(elapsed,.95)),
        advice_metrics=scored, matched_source_rule_metrics=paired_rules,
        assumptions='Actual advice route, provider and validation. Injected authenticated fixture and isolated SQL DB. Current input text verified byte-for-byte after production source reconstruction. Prior accepted passage is synthesized from the supplied value and timestamp. Actual reader discards manual, file and calendar authored time. Advice is optional; an unavailable response is scored as ABSTAIN. No reviewer decision or source lookup outside this fixture.',
        cases=observations)
    rules.encode(args.report, report)
    print(json.dumps({key: report[key] for key in ('case_count','received_http_status','successful_mock_advice','rule_advice_disagreements')}))


if __name__ == '__main__':
    main()

