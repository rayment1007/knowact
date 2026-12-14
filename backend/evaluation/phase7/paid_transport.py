"""Single-request, budget-guarded transport for the frozen synthetic Phase 7 corpus."""
from contextlib import contextmanager
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3
from time import perf_counter_ns

import httpx


BASE_URL = 'https://api.openai.com/v1'
MODEL = 'gpt-4o-mini'
# https://developers.openai.com/api/docs/models/gpt-4o-mini (standard text inference).
INPUT_NUSD = 150
OUTPUT_NUSD = 600
CONTEXT_LIMIT = 128_000
MAX_NUSD = 1_000_000_000
MAX_OUTPUT = 2_048


class PaidTransportError(RuntimeError):
    def __init__(self, code, http_status=None, elapsed_ms=0):
        self.code = code
        self.http_status = http_status
        self.elapsed_ms = elapsed_ms
        super().__init__(code)


class BudgetExceeded(PaidTransportError):
    pass


def _encoded(payload):
    allowed = {'model', 'messages', 'temperature', 'seed', 'max_tokens', 'max_completion_tokens',
               'response_format', 'service_tier'}
    if (set(payload) - allowed or payload.get('model') != MODEL or
            payload.get('service_tier', 'default') != 'default'):
        raise PaidTransportError('unpriced_request')
    messages = payload.get('messages')
    if not isinstance(messages, list) or not messages or not all(
        isinstance(m, dict) and set(m) == {'role', 'content'} and
        m['role'] in ('system', 'user') and isinstance(m['content'], str) for m in messages
    ):
        raise PaidTransportError('non_text_request')
    limits = [payload[k] for k in ('max_tokens', 'max_completion_tokens') if k in payload]
    if len(limits) != 1 or type(limits[0]) is not int or not 1 <= limits[0] <= MAX_OUTPUT:
        raise PaidTransportError('output_cap_required')
    body = json.dumps({**payload, 'service_tier': 'default'}, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False, allow_nan=False).encode('utf-8')
    # Bytes plus framing gives a conservative estimate for text and inline schemas. Reserve the
    # entire published model context as a hard ceiling including provider-side formatting.
    if len(body) + 1024 + limits[0] > CONTEXT_LIMIT:
        raise PaidTransportError('prompt_too_large')
    return body, limits[0]


class PaidTransport:
    """All warmups, both splits and any manual retry must share the same persistent ledger."""

    def __init__(self, ledger_path, api_key, *, base_url=BASE_URL, cap_usd='1.00'):
        if base_url != BASE_URL:
            raise PaidTransportError('unapproved_endpoint')
        cap = Decimal(str(cap_usd)) * MAX_NUSD
        if not cap.is_finite() or cap != cap.to_integral_value() or not 0 < cap <= MAX_NUSD:
            raise PaidTransportError('invalid_budget')
        self.cap = int(cap)
        self.path = Path(ledger_path).resolve()
        self._key = api_key.get_secret_value() if hasattr(api_key, 'get_secret_value') else api_key
        if not isinstance(self._key, str) or not self._key.strip():
            raise PaidTransportError('missing_key')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS guard_config (
                id INTEGER PRIMARY KEY CHECK(id = 1), cap_nusd INTEGER NOT NULL)''')
            db.execute('INSERT OR IGNORE INTO guard_config VALUES(1, ?)', (self.cap,))
            if db.execute('SELECT cap_nusd FROM guard_config').fetchone()[0] != self.cap:
                raise PaidTransportError('ledger_budget_mismatch')
            db.execute('''CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY, started_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                case_key TEXT NOT NULL, digest TEXT NOT NULL, state TEXT NOT NULL,
                reserved_nusd INTEGER NOT NULL, settled_nusd INTEGER NOT NULL DEFAULT 0,
                prompt_tokens INTEGER, completion_tokens INTEGER, cached_prompt_tokens INTEGER,
                elapsed_ms REAL, http_status INTEGER, code TEXT, response TEXT)''')
            db.execute('CREATE INDEX IF NOT EXISTS attempts_case ON attempts(case_key, id)')

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute('BEGIN IMMEDIATE')
                yield db
        finally:
            db.close()

    def totals(self):
        with self._db() as db:
            result = dict(db.execute('''SELECT COUNT(*) AS attempts,
                COALESCE(SUM(settled_nusd),0) AS settled_nusd,
                COALESCE(SUM(reserved_nusd),0) AS reserved_nusd,
                COALESCE(SUM(prompt_tokens),0) AS prompt_tokens,
                COALESCE(SUM(completion_tokens),0) AS completion_tokens,
                COALESCE(SUM(cached_prompt_tokens),0) AS cached_prompt_tokens,
                COUNT(CASE WHEN state='done' THEN 1 END) AS completed_calls,
                COUNT(CASE WHEN state='rejected' THEN 1 END) AS rejected_calls,
                COUNT(CASE WHEN reserved_nusd>0 THEN 1 END) AS uncertain_calls FROM attempts''').fetchone())
        return dict(result, cap_nusd=self.cap)

    def complete(self, payload, *, case_key):
        if not isinstance(case_key, str) or not case_key:
            raise PaidTransportError('case_key_required')
        encoded, output_cap = _encoded(payload)
        digest = hashlib.sha256(encoded).hexdigest()
        reservation = CONTEXT_LIMIT * INPUT_NUSD + output_cap * OUTPUT_NUSD
        with self._db() as db:
            previous = db.execute('SELECT * FROM attempts WHERE case_key=? ORDER BY id DESC LIMIT 1',
                                  (case_key,)).fetchone()
            if previous:
                if previous['digest'] != digest:
                    raise PaidTransportError('case_request_changed')
                if previous['state'] == 'done':
                    return json.loads(previous['response']), dict(cached=True, elapsed_ms=previous['elapsed_ms'],
                              charged_nusd=previous['settled_nusd'], attempt_id=previous['id'])
                # Only a new explicit invocation can retry a request known not to have reached OpenAI.
                if previous['state'] != 'connect_failed':
                    raise PaidTransportError(previous['code'] or 'attempt_in_progress', previous['http_status'],
                                             previous['elapsed_ms'] or 0)
            allocated = db.execute('SELECT COALESCE(SUM(reserved_nusd+settled_nusd),0) FROM attempts').fetchone()[0]
            if allocated + reservation > self.cap:
                raise BudgetExceeded('budget_exceeded')
            attempt_id = db.execute('INSERT INTO attempts(case_key,digest,state,reserved_nusd) VALUES(?,?,?,?)',
                                    (case_key, digest, 'pending', reservation)).lastrowid

        start = perf_counter_ns()
        try:
            response = httpx.post(BASE_URL + '/chat/completions', content=encoded, follow_redirects=False, trust_env=False,
                                  headers={'Authorization': 'Bearer ' + self._key, 'Content-Type': 'application/json'},
                                  timeout=60)
        except httpx.RequestError as exc:
            elapsed = (perf_counter_ns() - start) / 1_000_000
            preconnect = isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
            self._fail(attempt_id, 'connect_failed' if preconnect else 'uncertain',
                       'connect_failed' if preconnect else 'transport_uncertain', None, elapsed, preconnect)
        elapsed = (perf_counter_ns() - start) / 1_000_000
        status = response.status_code
        if status != 200:
            code = f'http_{status}'
            try:
                category = response.json()['error']['code']
                if category in ('insufficient_quota', 'invalid_api_key', 'model_not_found', 'rate_limit_exceeded',
                                'invalid_json_schema', 'unsupported_parameter', 'billing_hard_limit_reached'):
                    code = category
            except (ValueError, TypeError, KeyError):
                pass
            rejected = status in (400, 401, 403, 404, 422, 429)
            self._fail(attempt_id, 'rejected' if rejected else 'uncertain', code, status, elapsed, rejected)
        try:
            body = response.json()
            usage = body['usage']
            pin, pout = usage['prompt_tokens'], usage['completion_tokens']
            if type(pin) is not int or type(pout) is not int or not (0 <= pin <= CONTEXT_LIMIT and 0 <= pout <= output_cap):
                raise ValueError
            details = usage.get('prompt_tokens_details') or {}
            cached = details.get('cached_tokens', 0) if isinstance(details, dict) else 0
            if type(cached) is not int or not 0 <= cached <= pin:
                cached = 0
        except (KeyError, ValueError, TypeError, AttributeError):
            self._fail(attempt_id, 'uncertain', 'invalid_usage', status, elapsed, False)
        # Price all input at full rate even if the invoice grants a cache discount.
        cost = pin * INPUT_NUSD + pout * OUTPUT_NUSD
        with self._db() as db:
            db.execute('''UPDATE attempts SET state='done', reserved_nusd=0, settled_nusd=?,
                          prompt_tokens=?, completion_tokens=?, cached_prompt_tokens=?, elapsed_ms=?,
                          http_status=?, response=? WHERE id=?''',
                       (cost, pin, pout, cached, elapsed, status, json.dumps(body), attempt_id))
        return body, dict(cached=False, elapsed_ms=elapsed, charged_nusd=cost, attempt_id=attempt_id)

    def _fail(self, attempt_id, state, code, status, elapsed, release):
        with self._db() as db:
            db.execute('''UPDATE attempts SET state=?, code=?, http_status=?, elapsed_ms=?,
                          reserved_nusd=CASE WHEN ? THEN 0 ELSE reserved_nusd END WHERE id=?''',
                       (state, code, status, elapsed, release, attempt_id))
        raise PaidTransportError(code, status, elapsed) from None

