"""No embedding provider: exercise actual HTTPX streaming and total deadline."""
import asyncio
import json

import httpx
import pytest

from apis.memory.embedding import embed, validate, DIMENSIONS

LIMITS = {'max_texts': 2, 'max_input_bytes': 100, 'max_response_bytes': 20000, 'timeout_s': 1}


class Stream(httpx.AsyncByteStream):
    def __init__(self, chunks=(), hang=False):
        self.chunks, self.hang, self.closed = chunks, hang, False
    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk
        if self.hang:
            await asyncio.Event().wait()
    async def aclose(self):
        self.closed = True


def run(response, texts=None, limits=None):
    async def invoke():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response)) as client:
            return await embed(client, 'http://fixture/embeddings', texts or ['one'], limits or LIMITS)
    return asyncio.run(invoke())


def test_ordered_vectors_and_exact_input_encoding():
    async def invoke():
        def handle(request):
            assert request.content == '{"input":["é","two"]}'.encode()
            assert request.headers['accept-encoding'] == 'identity'
            return httpx.Response(200, json={'data': [
                {'index': 1, 'embedding': [2] * DIMENSIONS}, {'index': 0, 'embedding': [1] * DIMENSIONS}]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await embed(client, 'http://fixture/embeddings', ['é', 'two'], LIMITS)
    assert asyncio.run(invoke()) == [[1] * DIMENSIONS, [2] * DIMENSIONS]


@pytest.mark.parametrize('texts', [['x'] * 3, ['x' * 101], ['é' * 49], ['\n' * 49], [1]])
def test_input_refused_before_transport(texts):
    async def invoke():
        def forbidden(request):
            pytest.fail('oversized input reached provider')
        async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
            with pytest.raises(ValueError):
                await embed(client, 'http://fixture', texts, LIMITS)
    asyncio.run(invoke())


def test_stream_response_cap_closes_on_overflow():
    stream = Stream([b'x' * 60, b'x' * 41])
    with pytest.raises(ValueError, match='max_response_bytes'):
        run(httpx.Response(200, stream=stream), limits={**LIMITS, 'max_response_bytes': 100})
    assert stream.closed


def test_whole_attempt_deadline_closes_stalled_stream():
    stream = Stream([b'{'], hang=True)
    with pytest.raises(TimeoutError):
        run(httpx.Response(200, stream=stream), limits={**LIMITS, 'timeout_s': .02})
    assert stream.closed


@pytest.mark.parametrize('values', [[0] * 1023, [True] * 1024, [float('nan')] * 1024, [float('inf')] * 1024])
def test_wrong_dimension_or_nonfinite_vector_is_refused(values):
    # json.dumps intentionally permits nonstandard NaN/Infinity, as a bad server might.
    response = httpx.Response(200, content=json.dumps({'data': [{'index': 0, 'embedding': values}]}))
    with pytest.raises(ValueError, match='1024 finite numbers'):
        run(response)


@pytest.mark.parametrize('override', [{'max_texts': True}, {'timeout_s': float('inf')}, {'max_response_bytes': 0}])
def test_limits_are_explicit_and_validated(override):
    with pytest.raises(ValueError): validate({**LIMITS, **override})
    with pytest.raises(ValueError): validate({})
