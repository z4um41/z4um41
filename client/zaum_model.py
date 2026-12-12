"""Inside model client for the Zaum API. No signed-key or legacy endpoint fallback."""
import math
from urllib.parse import urlsplit

import httpx
from pydantic import TypeAdapter

from client.client import AllowanceRefused, RequestUnfit, ModelCallStopped
from api.schemas import MemoryToolResult, ModelCall, CallResult, QuoteResult, Pointers, Spend, MemoryResult, ContextResult, ContextAccess, BirthReceipt
from api.problems import Problem
from api.gate import WakeResult
from api.dialogue import Configuration


class ZaumModelClient:
    def __init__(self, origin, *, matrix_token, timeout_s, transport=None):
        url = urlsplit(origin)
        if (url.scheme not in ('http', 'https') or not url.netloc or url.path or url.query
                or url.fragment or url.username or url.password):
            raise ValueError('model API requires an explicit origin, without a path')
        if not matrix_token or not matrix_token.isascii() or not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError('Matrix token and positive timeout required')
        self.http = httpx.Client(base_url=origin, headers={'Authorization': 'Bearer ' + matrix_token},
                                 timeout=timeout_s, trust_env=False, follow_redirects=False, transport=transport)

    def close(self):
        self.http.close()

    def _call(self, method, path, payload=None, *, params=None):
        try:
            result = self.http.request(method, path, json=payload, params=params)
        except httpx.TransportError:
            # Do not retry an ambiguous paid call or log its authenticated Request object.
            raise ModelCallStopped('Zaum API transport failed; outcome may be unknown') from None
        if result.status_code != 200:
            if result.headers.get('content-type', '').split(';')[0] != 'application/problem+json':
                raise ModelCallStopped(f'Zaum API returned HTTP {result.status_code} without a problem document')
            try:
                body = Problem.model_validate(result.json()).model_dump(exclude_none=True)
                if body['status'] != result.status_code:
                    raise ValueError()
            except ValueError:
                raise ModelCallStopped('Zaum API returned an invalid problem document') from None
            if result.status_code == 402 and body.get('type') == 'urn:zaum:problem:funding-refused':
                raise AllowanceRefused(body['detail'], body)
            if result.status_code == 422 and body.get('type') == 'urn:zaum:problem:model-unfit':
                if not isinstance(body.get('attempts'), list) or not body['attempts']:
                    raise ModelCallStopped('Zaum API fit refusal has no attempt evidence')
                raise RequestUnfit(body['detail'], body)
            receipt = f"; call {body['call_id']}" if body.get('call_id') is not None else ""
            raise ModelCallStopped(f"Zaum API HTTP {result.status_code}: {body['type']}{receipt}")
        try:
            body = result.json()
            schema = {'/v1/beings': BirthReceipt, '/v1/dialogue': Configuration, '/v1/model-calls': CallResult | WakeResult, '/v1/model-calls/quote': QuoteResult,
                      '/v1/model-calls/pointers': Pointers, '/v1/funding/spend': Spend,
                      '/v1/tools/search_memory/calls': MemoryToolResult, '/v1/memory/search': MemoryResult, '/v1/context': ContextResult | ContextAccess}[path]
            return TypeAdapter(schema).validate_python(body).model_dump(by_alias=True)
        except ValueError:
            raise ModelCallStopped('Zaum API returned an invalid success document') from None

    def _payload(self, messages, tools, kind, max_tokens, work_ref, options):
        return ModelCall(messages=messages, tools=tools, kind=kind, max_tokens=max_tokens,
                         work_ref=work_ref, **options).model_dump(exclude_none=True)

    def chat(self, messages, tools=None, kind='chat', *, max_tokens, work_ref, **options):
        return self._call('POST', '/v1/model-calls',
                          self._payload(messages, tools, kind, max_tokens, work_ref, options))

    def quote(self, messages, tools=None, kind='chat', *, max_tokens, work_ref, **options):
        return self._call('POST', '/v1/model-calls/quote',
                          self._payload(messages, tools, kind, max_tokens, work_ref, options))

    def pointers(self):
        return self._call('GET', '/v1/model-calls/pointers')

    def spend(self):
        return self._call('GET', '/v1/funding/spend')

    def wake(self, operation, gate, message):
        return self._call('POST', '/v1/model-calls', {'kind': 'wake', 'operation': operation,
                          'gate': gate, 'message': message})
