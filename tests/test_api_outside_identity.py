"""Real HTTP and Workload API boundaries, offline keys; no live refusals."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from types import SimpleNamespace
import time
import json

from cryptography.hazmat.primitives.asymmetric import ec
import grpc
import jwt
import pytest
from spiffe._proto import workload_pb2, workload_pb2_grpc
from google.protobuf.struct_pb2 import Struct

from api.outside_identity import OutsideAuthentication, Settings
from tests.test_zaum_api import application, client, problem, BODY

ISSUER = 'spiffe://fixture.test'
SUBJECT = ISSUER + '/outside/prime'


class Registry:
    def __init__(self):
        self.rows = {(ISSUER, SUBJECT): {'being': 'prime', 'revoked_at': None}}
        self.reads = []

    @asynccontextmanager
    async def acquire(self, **kwargs):
        yield self

    async def fetchrow(self, query, issuer, subject, **kwargs):
        self.reads.append((issuer, subject))
        return self.rows.get((issuer, subject))


@pytest.fixture
def identities(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    calls = []
    class Verifier(workload_pb2_grpc.SpiffeWorkloadAPIServicer):
        def ValidateJWTSVID(self, request, context):
            calls.append(request.audience)
            assert ('workload.spiffe.io', 'true') in context.invocation_metadata()
            try:
                claims = jwt.decode(request.svid, key.public_key(), algorithms=['ES256'], audience=request.audience)
            except jwt.PyJWTError:
                context.abort(grpc.StatusCode.INVALID_ARGUMENT, 'invalid fixture token')
            fields = Struct(); fields.update(claims)
            return workload_pb2.ValidateJWTSVIDResponse(spiffe_id=claims['sub'], claims=fields)
    server = grpc.server(ThreadPoolExecutor(max_workers=2))
    workload_pb2_grpc.add_SpiffeWorkloadAPIServicer_to_server(Verifier(), server)
    # A short path keeps macOS Unix sockets below their 104-byte limit.
    import tempfile
    with tempfile.TemporaryDirectory(prefix='svid-') as directory:
        socket = 'unix://' + directory + '/api.sock'
        server.add_insecure_port(socket)
        server.start()
        settings = Settings(socket=socket, issuer=ISSUER, trust_domain='fixture.test', audience='zaum-api',
                            max_remaining_s=300, timeout_s=1.0)
        registry = Registry()
        auth = OutsideAuthentication(settings, registry)
        def mint(key_override=None, headers=None, **changes):
            claims = dict(iss=ISSUER, sub=SUBJECT, aud=['zaum-api'], exp=int(time.time()) + 120)
            claims.update(changes)
            return jwt.encode(claims, key_override or key, algorithm='ES256', headers={'kid': 'fixture', **(headers or {})})
        yield SimpleNamespace(auth=auth, registry=registry, mint=mint, calls=calls, server=server)
        server.stop(0).wait()


def app(fixture):
    instance = application(matrix=lambda r: pytest.fail('SPIFFE must never fall back to Matrix'),
                           tail=lambda r: pytest.fail('SPIFFE must never fall back to owner'))
    instance.state.auth.outside = fixture.auth
    return instance


def test_registered_outside_has_own_identity_and_no_inside_or_owner_rights(identities, capsys):
    token = identities.mint()
    headers = {'Authorization': 'SPIFFE ' + token}
    with client(app(identities)) as c:
        result = c.get('/v1/identity', headers=headers)
        assert result.json() == {'kind': 'outside', 'issuer': ISSUER, 'subject': SUBJECT, 'being': 'prime'}
        assert identities.calls == ['zaum-api']
        assert 'zaum.refusal' not in capsys.readouterr().err
        for path in ('/v1/status', '/status', '/v1/context?room_id=!room'):
            problem(c.get(path, headers=headers), 403)
            assert capsys.readouterr().err.count('zaum.refusal ') == 1
        problem(c.post('/v1/tools/search_memory/calls', headers=headers, json={'query': 'x', 'count': 1, 'scope': {}, 'operation': 'x', 'work_ref': 'work:1'}), 403)
        assert token not in capsys.readouterr().err


@pytest.mark.parametrize('case,status,cause', [('expired',401,'expired_token'), ('issuer',401,'unknown_token'),
    ('subject',403,'no_grant'), ('wrong-domain',401,'unknown_token'), ('audience',401,'unknown_token'),
    ('signature',401,'unknown_token'), ('type',401,'unknown_token'), ('long-lived',401,'unknown_token'), ('malformed',401,'malformed')])
def test_refusal_once_with_problem_and_no_credentials_in_logs(identities, capsys, case, status, cause):
    variants = {'expired': {'exp': int(time.time())-1}, 'issuer': {'iss': 'spiffe://unknown.test'},
        'subject': {'sub': ISSUER + '/outside/stranger'}, 'wrong-domain': {'sub': 'spiffe://other.test/outside/prime'},
        'audience': {'aud': ['wrong-service']}, 'long-lived': {'exp': int(time.time())+3600},
        'type': {'headers': {'typ': 'not-a-JWT'}},
        'signature': {'key_override': ec.generate_private_key(ec.SECP256R1())}}
    token = 'not-a-jwt' if case == 'malformed' else identities.mint(**variants[case])
    with client(app(identities), owner=True) as c:
        result = c.get('/v1/identity', headers={'Authorization': 'SPIFFE ' + token})
        problem(result, status)
    logs = capsys.readouterr().err
    assert logs.count('zaum.refusal ') == 1
    refusal = next(line.removeprefix('zaum.refusal ') for line in logs.splitlines() if line.startswith('zaum.refusal '))
    assert json.loads(refusal)['cause'] == cause
    assert token not in logs and token not in result.text
    if case != 'subject':
        assert not identities.registry.reads


def test_registration_is_reread_and_revocation_is_immediate(identities, capsys):
    headers = {'Authorization': 'SPIFFE ' + identities.mint()}
    with client(app(identities)) as c:
        assert c.get('/v1/identity', headers=headers).status_code == 200
        identities.registry.rows[(ISSUER, SUBJECT)]['revoked_at'] = 'revoked'
        problem(c.get('/v1/identity', headers=headers), 401)
    assert len(identities.registry.reads) == 2
    logs = capsys.readouterr().err
    refusal = next(line.removeprefix('zaum.refusal ') for line in logs.splitlines() if line.startswith('zaum.refusal '))
    assert json.loads(refusal)['cause'] == 'revoked_token'


def test_verifier_outage_is_visible_without_fallback(identities, capsys):
    identities.server.stop(0).wait()
    with client(app(identities), owner=True) as c:
        problem(c.get('/v1/identity', headers={'Authorization': 'SPIFFE ' + identities.mint()}), 503)
    assert not identities.registry.reads
    assert 'zaum.refusal ' not in capsys.readouterr().err


def test_configuration_has_no_implicit_issuer_audience_or_socket():
    with pytest.raises(ValueError):
        Settings.model_validate({})


def test_registration_store_outage_is_visible(identities, monkeypatch):
    async def unavailable(*args, **kwargs):
        raise TimeoutError('private connection detail')
    monkeypatch.setattr(identities.registry, 'fetchrow', unavailable)
    with client(app(identities)) as c:
        result = c.get('/v1/identity', headers={'Authorization': 'SPIFFE ' + identities.mint()})
        problem(result, 503)
        assert 'private connection' not in result.text


def test_outside_model_calls_keep_registered_being_side_and_envelope_path(identities):
    from unittest.mock import AsyncMock, patch
    from starlette.responses import JSONResponse
    for route, executor in [('/v1/model-calls', 'execute_chat'), ('/v1/model-calls/quote', 'execute_quote')]:
        with patch('api.app.models.' + executor, new=AsyncMock(return_value=JSONResponse(
                {'error': 'Installation envelope stopped'}, status_code=402))) as execute, client(app(identities)) as c:
            result = c.post(route, headers={'Authorization': 'SPIFFE ' + identities.mint()}, json=BODY)
            problem(result, 402)
            assert execute.await_args.args[1:3] == ('prime', 'outside')
            assert execute.await_args.kwargs == {'allow_fallbacks': False}
