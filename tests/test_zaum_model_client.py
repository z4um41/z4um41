import json
from pathlib import Path

import httpx
import pytest
from client.zaum_model import ZaumModelClient
from client.client import AllowanceRefused, RequestUnfit, ModelCallStopped
from inside.run import model_client


def client(handler):
    return ZaumModelClient('http://api', matrix_token='matrix-test', timeout_s=5,
                           transport=httpx.MockTransport(handler))


def test_explicit_kind_work_and_new_routes_only():
    seen = []
    def handler(request):
        seen.append(request)
        assert request.headers['authorization'] == 'Bearer matrix-test'
        assert not any('zaum' in h.lower() for h in request.headers)
        body = {'call_id': 1, 'route': 'host/model/name', 'fallback_used': False, 'attempts': [],
                'message': {'content': 'ok'}, 'finish_reason': 'stop', 'usage': {}, 'cost_usd': 0}
        if request.url.path.endswith('/quote'):
            body = {'quotes': [], 'allowance': {}}
        elif request.url.path.endswith('/pointers'):
            body = {'being': 'prime', 'pointers': {}, 'analyses': {}, 'how_to_change': 'owner'}
        elif request.url.path.endswith('/spend'):
            body = {'being': 'prime', 'sides': {}, 'today_usd': 0, 'last_hour_usd': 0,
                    'all_beings_today_usd': 0, 'last_refused_for_credit': None, 'text': 'test'}
        return httpx.Response(200, json=body)
    with_client = client(handler)
    for kind in ('chat', 'summary'):
        with_client.chat([{'role': 'user', 'content': 'x'}], kind=kind, work_ref='work:21', max_tokens=2048)
        with_client.quote([{'role': 'user', 'content': 'x'}], kind=kind, work_ref='work:21', max_tokens=2048)
    with_client.pointers()
    with_client.spend()
    assert [r.url.path for r in seen] == ['/v1/model-calls', '/v1/model-calls/quote'] * 2 + [
        '/v1/model-calls/pointers', '/v1/funding/spend']
    assert [json.loads(r.content)['kind'] for r in seen[:4]] == ['chat', 'chat', 'summary', 'summary']
    assert all(json.loads(r.content)['work_ref'] == 'work:21' for r in seen[:4])
    with_client.close()


@pytest.mark.parametrize('status,code,exception', [(402, 'funding-refused', AllowanceRefused),
    (422, 'model-unfit', RequestUnfit), (422, 'request', ModelCallStopped), (503, 'identity-unavailable', ModelCallStopped)])
def test_problem_types_are_distinct_and_never_retried(status, code, exception):
    calls = []
    body = {'status': status, 'type': 'urn:zaum:problem:' + code, 'detail': 'test', 'title': 'test', 'instance': '/v1/model-calls',
            'attempts': [{'route': 'host/model/name', 'unfit': 'overflow', 'fit': {'input_tokens': 100}}]}
    def handler(request):
        calls.append(request)
        return httpx.Response(status, headers={'content-type': 'application/problem+json'}, json=body)
    c = client(handler)
    with pytest.raises(exception) as caught:
        c.chat([{'role': 'user', 'content': 'x'}], work_ref='work:1', max_tokens=4)
    assert len(calls) == 1
    if exception is RequestUnfit:
        assert caught.value.body['attempts'][0]['fit']['input_tokens'] == 100
    c.close()


def test_transport_failure_does_not_leak_or_retry():
    calls = []
    def fail(request):
        calls.append(request)
        raise httpx.ReadTimeout('matrix-test private body')
    c = client(fail)
    with pytest.raises(ModelCallStopped, match='outcome may be unknown') as error:
        c.chat([{'role': 'user', 'content': 'x'}], work_ref='work:1', max_tokens=4)
    assert 'matrix-test' not in str(error.value)
    assert len(calls) == 1
    c.close()


def test_prime_selects_matrix_client_without_loading_signing_key(tmp_path):
    cfg = json.loads(Path('beings/prime/inside.json').read_text())
    assert 'model_api' not in cfg
    (tmp_path / 'matrix-token').write_text('test-matrix')
    c = model_client(cfg, tmp_path)
    assert isinstance(c, ZaumModelClient)
    c.close()
    with pytest.raises(ValueError, match='never both'):
        model_client({**cfg, 'model_api': 'http://old'}, tmp_path)


def test_invalid_success_is_a_stop_not_an_answer_or_retry():
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={'unexpected': 'private response'})
    c = client(handler)
    with pytest.raises(ModelCallStopped, match='invalid success'):
        c.chat([{'role': 'user', 'content': 'x'}], work_ref='work:1', max_tokens=4)
    assert len(calls) == 1
    c.close()


@pytest.mark.parametrize('cause', ['no_profile', 'unrenderable'])
def test_fit_refusal_without_measurement_is_still_unfit(cause):
    body = {'status': 422, 'type': 'urn:zaum:problem:model-unfit', 'detail': 'cannot measure',
            'title': 'Unprocessable Entity', 'instance': '/v1/model-calls',
            'attempts': [{'route': 'host/model/name', 'unfit': cause}]}
    c = client(lambda r: httpx.Response(422, headers={'content-type': 'application/problem+json'}, json=body))
    with pytest.raises(RequestUnfit) as error:
        c.chat([{'role': 'user', 'content': 'x'}], work_ref='work:1', max_tokens=4)
    assert error.value.body['attempts'][0]['unfit'] == cause
    c.close()
