"""Run the frozen synthetic Phase 7 comparison and extraction through the configured OpenAI model."""
import argparse
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from multiprocessing.util import Finalize
import os
from pathlib import Path
import sys
from time import perf_counter_ns


HERE = Path(__file__).resolve().parent
MODEL = 'gpt-4o-mini'
SPLIT_HASHES = {
    'development': 'cb234f92d2d65f5304afe14ea08c9a508eafdcba49181c6d170f4d3c5625e96d',
    'holdout': '041da4461294336e0710fc961948a5fc6ae4253d389de1f2bbbc4425d52aa3be',
}


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def import_runtime(backend):
    sys.path[:0] = [str(backend / 'evaluation' / 'phase7'), str(backend)]
    import run_local_v1 as local
    return local


def configured_transport(backend, ledger):
    from app.config import Settings
    from paid_transport import PaidTransport

    try:
        settings = Settings(_env_file=backend / '.env')
    except ValueError:
        raise SystemExit('Unable to validate backend settings.') from None
    endpoint = settings.llm_base_url or os.environ.get('OPENAI_BASE_URL') or 'https://api.openai.com/v1'
    if settings.ai_provider != 'llm' or settings.llm_model != MODEL or not settings.llm_api_key:
        raise SystemExit('Expected a configured gpt-4o-mini project credential.')
    if endpoint.rstrip('/') != 'https://api.openai.com/v1':
        raise SystemExit('The configured endpoint is outside this benchmark.')
    return PaidTransport(ledger, settings.llm_api_key, base_url=endpoint.rstrip('/'), cap_usd='1.00'), settings.llm_max_output_tokens


def hosted_provider(transport, max_tokens):
    from app.core.services.ai_provider import AIProviderError, LLMProvider
    from openai.lib._pydantic import to_strict_json_schema
    from paid_transport import PaidTransportError

    class HostedProvider(LLMProvider):
        def __init__(self):
            self._model = MODEL
            self.calls = []
            self.contracts = {}

        def _complete(self, system, user, response_model):
            contract = response_model.__name__
            context = json.loads(user)
            arm = ('hybrid' if 'rule_relationship' in context else 'model_only') if self.stage == 'comparison' else (
                f"segment{context['selected_context']['segment_index']}")
            case_key = '/'.join([self.split, self.stage, self.case_id, arm])
            schema = to_strict_json_schema(response_model)
            self.contracts[contract] = dict(prompt_sha256=digest(system),
                schema_sha256=digest(json.dumps(schema, sort_keys=True, separators=(',', ':'))))
            payload = dict(model=MODEL, max_tokens=max_tokens, temperature=0,
                messages=[dict(role='system', content=system), dict(role='user', content=user)],
                response_format=dict(type='json_schema', json_schema=dict(name=contract, strict=True, schema=schema)))
            call = dict(contract=contract, arm=arm, input_sha256=digest(user))
            self.calls.append(call)
            start = perf_counter_ns()
            try:
                body, info = transport.complete(payload, case_key=case_key)
            except PaidTransportError as exc:
                call.update(failure=exc.code, http_status=exc.http_status, elapsed_ms=exc.elapsed_ms)
                raise
            call.update(info)
            call['transport_wall_ms'] = (perf_counter_ns() - start) / 1_000_000
            try:
                usage = body.get('usage') or {}
                for key in ('prompt_tokens', 'completion_tokens'):
                    if type(usage.get(key)) is int:
                        call[key] = usage[key]
                call['returned_model'] = body.get('model')
                choice = body['choices'][0]
                call['finish'] = choice['finish_reason']
                if choice['finish_reason'] != 'stop' or choice['message'].get('refusal'):
                    raise ValueError('Incomplete structured response')
                return response_model.model_validate_json(choice['message']['content'])
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                call['failure'] = 'INVALID_STRUCTURED_RESPONSE'
                raise AIProviderError('Invalid hosted structured response') from exc

    return HostedProvider()


def restore_latency(row, stage, calls):
    # Replace replay/ledger time with the original HTTP latency; keep local work measured on this run.
    def delta(items):
        return sum(c['elapsed_ms'] - c['transport_wall_ms'] for c in items)

    if stage == 'comparison' and calls:
        for arm, result in [('model_only', 'llm_ms'), ('hybrid', 'advice_ms')]:
            row[result] = round(row[result] + delta(c for c in calls if c['arm'] == arm), 4)
        row['hybrid_ms'] = round(row['rule_ms'] + row['advice_ms'], 4)
    if stage == 'extraction' and row['elapsed_ms'] is not None:
        row['elapsed_ms'] = round(row['elapsed_ms'] + delta(calls), 4)
    for call in calls:
        call.pop('transport_wall_ms', None)


def evaluate_one(local, test_db, engine, provider, split, job):
    from paid_transport import PaidTransportError

    stage, data = job
    provider.split, provider.stage, provider.case_id = split, stage, data['id']
    provider.calls.clear()
    try:
        if stage == 'comparison':
            row = local.comparison(test_db, engine, data, provider)
            row['gold'] = data['relationship']
        else:
            row = local.extract(test_db, engine, data, provider)
    except PaidTransportError as exc:
        return dict(stopped=dict(stage=stage, case_id=data['id'], code=exc.code,
            http_status=exc.http_status, calls=provider.calls.copy()), contracts=provider.contracts.copy())
    calls = provider.calls.copy()
    restore_latency(row, stage, calls)
    row.update(calls=calls, source_kind=data['source_kind'], fact_type=data['fact_type'])
    return dict(stage=stage, observation=row, contracts=provider.contracts.copy())


def initialize_worker(backend, ledger, split):
    global worker_state, close_engine
    local = import_runtime(backend)
    guard, max_tokens = configured_transport(backend, ledger)
    test_db = local.rules.runtime(backend)
    engine_context = contextmanager(test_db.engine.__wrapped__)()
    worker_state = local, test_db, engine_context.__enter__(), hosted_provider(guard, max_tokens), split
    close_engine = Finalize(None, engine_context.__exit__, args=(None, None, None), exitpriority=10)


def worker_job(job):
    return evaluate_one(*worker_state, job)


def process_jobs(jobs, workers, backend, ledger, split):
    if workers == 1:
        initialize_worker(backend, ledger, split)
        try:
            for job in jobs:
                result = worker_job(job)
                yield result
                if 'stopped' in result:
                    return
        finally:
            close_engine()
        return
    pending = iter(jobs)
    with ProcessPoolExecutor(workers, initializer=initialize_worker, initargs=(backend, ledger, split)) as pool:
        futures = set()
        halted = False
        while True:
            while not halted and len(futures) < workers:
                job = next(pending, None)
                if job is None:
                    break
                futures.add(pool.submit(worker_job, job))
            if not futures:
                return
            done, futures = wait(futures, return_when=FIRST_COMPLETED)
            for future in done:
                result = future.result()
                halted |= 'stopped' in result
                yield result


def scores(local, comparisons, arm):
    result = local.summary(comparisons, arm)
    if arm != 'rule':
        result['timing_ms'].pop('p95_target')
        result['timing_ms'].pop('p95_pass')
    return result


def update_report(local, report, guard, target):
    comparisons, sources = report['comparison'], report['extraction']
    for arm in ('rule', 'hybrid', 'llm'):
        report[arm] = scores(local, comparisons, arm)
    report.update(
        comparison_cases=len(comparisons), extraction_cases=len(sources),
        fallbacks=dict(Counter(r['fallback'] for r in comparisons if 'fallback' in r)),
        extraction_status=dict(Counter(r['status'] for r in sources)), extraction_counts=local.extraction.tally(sources),
        published_proposals=sum(r['published'] for r in sources),
        supported_proposals=sum(r['published_supported'] for r in sources),
        gold_rows_with_supported_proposal=sum(r['kind'] == 'comparison' and r['published_supported'] > 0 for r in sources),
        controls=[r['id'] for r in sources if r['kind'] != 'comparison' and r['published']],
        ledger_totals_at_checkpoint=guard.totals(),
    )
    durations = [r['elapsed_ms'] for r in sources if r['elapsed_ms'] is not None]
    report['extraction_timing_ms'] = dict(sample_count=len(durations), p50=local.rules.quantile(durations, .50),
                                          p95=local.rules.quantile(durations, .95))
    calls = [call for r in comparisons + sources + report['stops'] for call in r['calls']]
    valid = [c for c in calls if 'attempt_id' in c]
    report['recorded_calls'] = dict(successful_http_observations=len(valid), replayed=sum(c['cached'] for c in valid),
        missing_usage=sum('prompt_tokens' not in c or 'completion_tokens' not in c for c in valid),
        prompt_tokens=sum(c.get('prompt_tokens', 0) for c in valid),
        completion_tokens=sum(c.get('completion_tokens', 0) for c in valid),
        associated_nusd=sum({c['attempt_id']: c['charged_nusd'] for c in valid}.values()),
        returned_models=dict(Counter(c.get('returned_model') or 'unknown' for c in valid)))
    tmp = target.with_name(target.name + '.tmp')
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(tmp, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', type=Path, default=HERE.parents[1])
    parser.add_argument('--split', choices=list(SPLIT_HASHES), required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--ledger', type=Path, required=True)
    parser.add_argument('--comparison-limit', type=int, default=50)
    parser.add_argument('--extraction-limit', type=int, default=55)
    parser.add_argument('--workers', type=int, choices=range(1, 5), default=1)
    args = parser.parse_args()
    if args.report.exists():
        parser.error('Choose a new report path; the shared ledger replays completed requests.')
    if not 0 <= args.comparison_limit <= 50 or not 0 <= args.extraction_limit <= 55:
        parser.error('Limits are outside the frozen split.')
    backend, ledger = args.backend.resolve(), args.ledger.resolve()
    local = import_runtime(backend)
    corpus = backend / 'evaluation' / 'phase7'
    manifest = local.validate(corpus)
    if any(manifest[k]['sha256'] != h for k, h in SPLIT_HASHES.items()):
        parser.error('This runner accepts only the frozen synthetic corpus.')
    from paid_transport import __file__ as transport_file
    guard, max_tokens = configured_transport(backend, ledger)
    data = [json.loads(line) for line in (corpus / manifest[args.split]['file']).read_text(encoding='utf8').splitlines()]
    comparisons = [r for r in data if r['case_kind'] == 'comparison'][:args.comparison_limit]
    jobs = [('comparison', r) for r in comparisons] + [('extraction', r) for r in data[:args.extraction_limit]]
    started = perf_counter_ns()
    checksums = {Path(f).name: local.rules.digest(Path(f)) for f in (
        __file__, transport_file, local.__file__, local.extraction.__file__, local.rules.__file__)}
    report = dict(split=args.split, manifest=manifest, state='running', model=MODEL,
        provider='OpenAI', max_output_tokens=max_tokens, temperature=0, warmup_calls=0, automatic_retries=0,
        requested=dict(comparison=args.comparison_limit, extraction=args.extraction_limit),
        timestamp_utc=datetime.now(timezone.utc).isoformat(), workers=args.workers,
        versions=dict(harness_sha256=checksums, product=local.fixtures.lock(backend)),
        comparison=[], extraction=[], contracts={}, stops=[])
    update_report(local, report, guard, args.report)
    for i, result in enumerate(process_jobs(jobs, args.workers, backend, ledger, args.split), 1):
        report['contracts'].update(result['contracts'])
        if 'stopped' in result:
            report['stops'].append(result['stopped'])
        else:
            report[result['stage']].append(result['observation'])
        report['wall_ms'] = local.elapsed(started)
        update_report(local, report, guard, args.report)
        if i % 5 == 0 or 'stopped' in result:
            print(args.split, i, '/', len(jobs), report['ledger_totals_at_checkpoint'], flush=True)
    order = {r['id']: i for i, r in enumerate(data)}
    for stage in ('comparison', 'extraction'):
        report[stage].sort(key=lambda r: order[r['id']])
    report['state'] = 'stopped' if report['stops'] else 'completed_requested_cases'
    report['wall_ms'] = local.elapsed(started)
    update_report(local, report, guard, args.report)
    print(report['state'], report['comparison_cases'], report['extraction_cases'], flush=True)
    return 2 if report['stops'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
