"""Measure the production rule comparator on isolated, frozen comparison inputs."""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import sqlite3
import sys
from time import perf_counter_ns
from uuid import uuid4

HERE = Path(__file__).resolve().parent
CLASSES = ('NEW', 'SAME', 'REVISION', 'CONFLICT', 'UNCLEAR')
INPUTS = ('source_kind', 'title', 'text', 'evidence', 'source_time', 'accepted_source_time',
          'fact_type', 'candidate_value', 'candidate_project', 'candidate_identity',
          'reference_project', 'reference_identity', 'candidate_identity_verified', 'accepted_before')
OPTIONAL_INPUTS = ('candidate_occurrence', 'calendar_occurrence', 'candidate_subject', 'reference_occurrence')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def lock(backend):
    dependencies = [backend / 'app/core/fact_models.py', backend / 'tests/conftest.py',
                    *sorted((backend / 'app/core/services').glob('fact*.py'))]
    return {'harness_sha256': digest(Path(__file__)), 'production_and_fixture_sha256': {
        path.relative_to(backend).as_posix(): digest(path) for path in dependencies}}


def encode(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def runtime(backend):
    os.environ.update(AI_PROVIDER='mock', EMBEDDING_PROVIDER='mock', DATABASE_URL='sqlite+pysqlite:///:memory:')
    sys.path[:0] = [str(backend), str(backend / 'tests')]
    # Reuse the same PostgreSQL type mappings, foreign keys, and isolated SQL database as the backend tests.
    import conftest
    return conftest


def value(kind, raw):
    from app.core.services.fact_memory_service import _fact_value
    date = raw if kind in {'MEETING_TIME', 'DEADLINE'} else None
    timestamp = None
    if date and 'T' in date:
        timestamp, date = date, None
    return _fact_value(date, raw if kind == 'PROJECT_STATUS' else None, raw if kind == 'DECISION' else None,
                       raw if kind == 'RESPONSIBLE_PERSON' else None, timestamp)


def moment(raw):
    if raw is None:
        return None
    parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Authored timestamps must include a time zone')
    return parsed.astimezone(timezone.utc)


def setup(db, data, user):
    from app.core.fact_models import FactEvidence, FactEvidenceLink, FactIdentity, FactProposal, FactSourceSnapshot, FactVersion
    from app.core.models import BusinessEntity
    from app.core.services.fact_resolution_service import FactResolutionService
    from app.core.services.fact_sources import FactSourceRead

    scope = dict(organization_id=user.organization_id, workspace_owner_id=user.id)
    def save(obj):
        db.add(obj)
        db.flush()
        return obj

    project_name = data['candidate_project'] or data['reference_project']
    identity_name = data['candidate_identity'] or data['reference_identity']
    kind = data['fact_type']
    project = save(BusinessEntity(**scope, entity_type='PROJECT', name=project_name))
    identity = save(FactIdentity(**scope, project_id=project.id, fact_type=kind,
                                 canonical_key=identity_name, occurrence_key=data.get('candidate_occurrence') or ''))
    comparable_head = (project_name == data['reference_project'] and identity_name == data['reference_identity']
                       and (data.get('reference_occurrence') is None
                            or (data.get('candidate_occurrence') or '') == data['reference_occurrence']))
    head = None
    def passage(text, authored, source_kind):
        origin = hashlib.sha256(uuid4().bytes).hexdigest()
        fingerprint = hashlib.sha256((text or '').encode()).hexdigest()
        snapshot = save(FactSourceSnapshot(**scope, source_id=uuid4(), source_kind=source_kind, origin_key=origin,
                                           source_fingerprint=fingerprint, source_time=moment(authored)))
        evidence = save(FactEvidence(**scope, snapshot_id=snapshot.id, excerpt=text, excerpt_hash=fingerprint))
        return snapshot, evidence

    if comparable_head and data['accepted_before'] is not None:
        head = save(FactVersion(**scope, identity_id=identity.id, approved_by=user.id, version_number=1,
                                value_json=value(kind, data['accepted_before'])))
        _, prior = passage('Previously reviewed evidence', data['accepted_source_time'], 'source')
        save(FactEvidenceLink(**scope, identity_id=identity.id, version_id=head.id, evidence_id=prior.id,
                              evidence_key=prior.excerpt_hash))
    snapshot, evidence = passage(data['evidence'], data['source_time'], data['source_kind'])
    source = FactSourceRead(kind=data['source_kind'], source_id=snapshot.source_id, origin_key=snapshot.origin_key,
                            fingerprint=snapshot.source_fingerprint, title=data['title'] or '', text=data['text'],
                            source_time=snapshot.source_time, locator={'calendar_occurrence': data.get('calendar_occurrence')},
                            source=None)
    proposal = save(FactProposal(**scope, identity_id=identity.id, evidence_id=evidence.id, revision=1,
                                 value_json=value(kind, data['candidate_value']), relationship='UNCLEAR',
                                 comparison_ready=False, status='PENDING', extraction_context={
                                     'subject': data.get('candidate_subject') or identity_name,
                                     'identity_unverified': not data['candidate_identity_verified']}))
    service = FactResolutionService(db, owner_id=user.id, org_id=user.organization_id)
    return service, (proposal, head, source, evidence, snapshot)


def predict(test_db, engine, data):
    from fastapi import HTTPException
    with contextmanager(test_db.db_session.__wrapped__)(engine) as db:
        user = test_db.seeded_user.__wrapped__(db)['user']
        try:
            if data['candidate_value'] is None or not data['evidence']:
                return {'prediction': 'ABSTAIN', 'reason': 'MISSING_CANDIDATE_OR_PASSAGE', 'elapsed_ms': None}
            service, args = setup(db, data, user)
        except HTTPException as error:
            return {'prediction': 'ABSTAIN', 'reason': f'INPUT_{error.status_code}: {error.detail}', 'elapsed_ms': None}
        started = perf_counter_ns()
        try:
            result = service.assess(*args)
            prediction = result['relationship']
            reason = result['reason_codes'][-1]
        except HTTPException as error:
            prediction = 'ABSTAIN'
            reason = f'HTTP_{error.status_code}: {error.detail}'
        elapsed_ms = (perf_counter_ns() - started) / 1_000_000
        return {'prediction': prediction, 'reason': reason, 'elapsed_ms': round(elapsed_ms, 6)}


def ratio(n, d):
    return round(n / d, 6) if d else None


def quantile(samples, p):
    return sorted(samples)[math.ceil(len(samples) * p) - 1] if samples else None


def metrics(rows):
    labels = (*CLASSES, 'ABSTAIN')
    matrix = {g: dict.fromkeys(labels, 0) for g in CLASSES}
    for row in rows:
        matrix[row['gold']][row['prediction']] += 1
    per_class, f1_scores = {}, []
    for cls in CLASSES:
        tp, total = matrix[cls][cls], sum(matrix[cls].values())
        predicted = sum(line[cls] for line in matrix.values())
        fp, fn = predicted - tp, total - tp
        score = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0
        f1_scores.append(score)
        per_class[cls] = dict(support=total, predicted=predicted, tp=tp, fp=fp, fn=fn,
                              precision=ratio(tp, predicted) or 0, recall=ratio(tp, total) or 0, f1=round(score, 6))
    def changes(classes):
        return {'classes': sorted(classes), 'false_changes': sum(row['prediction'] in classes and row['gold'] not in classes for row in rows),
                'missed_changes': sum(row['prediction'] not in classes and row['gold'] in classes for row in rows)}
    size = len(rows)
    missing = sum(line['ABSTAIN'] for line in matrix.values())
    unclear = sum(line['UNCLEAR'] for line in matrix.values())
    times = [r['elapsed_ms'] for r in rows if r['elapsed_ms'] is not None]
    p95 = quantile(times, .95)
    f1 = sum(f1_scores) / len(CLASSES)
    return {'case_count': size, 'confusion_gold_rows_prediction_columns': matrix, 'per_class': per_class,
            'macro_f1': round(f1, 6), 'target_macro_f1': .8, 'macro_f1_pass': f1 >= .8,
            'abstained': missing, 'predicted_unclear': unclear, 'gold_unclear': per_class['UNCLEAR']['support'],
            'prediction_coverage': ratio(size - missing, size), 'decisive_coverage': ratio(size - missing - unclear, size),
            'reported_changed_existing_fact': changes({'REVISION', 'CONFLICT'}), 'asserted_replacement': changes({'REVISION'}),
            'timing_ms': {'sample_count': len(times), 'p50': quantile(times, .50), 'p95': p95, 'p95_target': 100,
                          'p95_pass': p95 is not None and p95 <= 100}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', type=Path, default=HERE.parents[1])
    parser.add_argument('--freeze', action='store_true', help='Write initial code lock before holdout is opened')
    parser.add_argument('--corpus', type=Path)
    parser.add_argument('--report', type=Path)
    parser.add_argument('--expect-sha256', help='Require the preregistered corpus SHA-256')
    parser.add_argument('--lock', type=Path, default=HERE / 'rules-lock-v1.json')
    args = parser.parse_args()
    backend = args.backend.resolve()
    current = lock(backend)
    if args.freeze:
        if args.lock.exists():
            parser.error('Lock already exists; preserve this freeze and use a new version')
        encode(args.lock, current)
        return
    if not args.corpus or not args.report:
        parser.error('Supply --corpus and --report')
    if json.loads(args.lock.read_text(encoding='utf-8')) != current:
        parser.error('Source differs from registered harness or production files')
    raw_corpus = args.corpus.read_bytes()
    corpus_hash = hashlib.sha256(raw_corpus).hexdigest()
    if args.expect_sha256 and corpus_hash != args.expect_sha256.lower():
        parser.error('Input corpus differs from the registered digest')
    records = [json.loads(line) for line in raw_corpus.decode('utf-8-sig').splitlines() if line.strip()]
    if len({r['id'] for r in records}) != len(records):
        raise ValueError('Duplicate case ID')
    included = [r for r in records if r['case_kind'] == 'comparison']
    if not included:
        raise ValueError('No comparison cases')
    test_db = runtime(backend)
    from app.core.services.fact_resolution_service import RULE_VERSION
    import sqlalchemy
    observations = []
    with contextmanager(test_db.engine.__wrapped__)() as engine:
        # The warmup uses a label-free fixed source independent of both splits.
        warmup = dict(source_kind='source', title='Sample', text='The example deadline is 2026-11-25.',
                      evidence='The example deadline is 2026-11-25.', source_time=None, accepted_source_time=None,
                      fact_type='DEADLINE', candidate_value='2026-11-25', candidate_project='Sample',
                      candidate_identity='example', reference_project='Sample', reference_identity='example',
                      candidate_identity_verified=True, accepted_before=None)
        predict(test_db, engine, warmup)
        start = perf_counter_ns()
        for row in included:
            inputs = {k: row[k] for k in INPUTS}
            inputs.update({k: row.get(k) for k in OPTIONAL_INPUTS})
            observations.append({'id': row['id'], **predict(test_db, engine, inputs)})
        wall_ms = round((perf_counter_ns() - start) / 1_000_000, 3)
    # Join gold once all predictions are complete. Review and accepted_after never enter the model.
    labels = {r['id']: r['relationship'] for r in included}
    for obs in observations:
        obs['gold'] = labels[obs['id']]
    report = {'version': 1, 'rule_version': RULE_VERSION, 'corpus': args.corpus.name,
              'corpus_sha256': corpus_hash, 'code_lock_sha256': digest(args.lock),
              'case_kinds': dict(Counter(row['case_kind'] for row in records)), 'rule_path': 'FactResolutionService.assess',
              'environment': {'python': platform.python_version(), 'os': platform.platform(),
                              'sqlalchemy': sqlalchemy.__version__, 'sqlite': sqlite3.sqlite_version},
              'provider_requests': 0, 'provider_cost_usd': 0, 'retries': 0, 'measured_wall_ms': wall_ms,
              'timing_scope': 'One independent warmup. Nearest-rank quantiles of assess only, including SQL reads. Excludes fixture construction and review.',
              'assumptions': 'Resolved candidate and evidence are supplied. Verified distinct identity or project has no accepted head. One accepted evidence timestamp per existing head. No other pending candidate or prior alias. Each case rolls back.',
              **metrics(observations), 'cases': observations}
    encode(args.report, report)
    print(json.dumps({k: report[k] for k in ('case_count', 'macro_f1', 'timing_ms', 'abstained')}))


if __name__ == '__main__':
    main()

