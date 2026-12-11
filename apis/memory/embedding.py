"""Bound one embedding transport attempt; durable admission is a separate gate."""
import asyncio
import json
import math

DIMENSIONS = 1024  # memory.chunks.embedding in 001_memory.sql


def validate(limits):
    fields = {'max_texts', 'max_input_bytes', 'max_response_bytes', 'timeout_s'}
    if not isinstance(limits, dict) or set(limits) != fields:
        raise ValueError(f'memory.embedding_limits requires exactly {sorted(fields)}')
    for key in fields - {'timeout_s'}:
        if type(limits[key]) is not int or limits[key] < 1:
            raise ValueError(f'memory.embedding_limits.{key} must be a positive integer')
    seconds = limits['timeout_s']
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('memory.embedding_limits.timeout_s must be finite and positive')


async def embed(client, url, texts, limits):
    validate(limits)
    if not isinstance(texts, list) or not 1 <= len(texts) <= limits['max_texts']:
        raise ValueError('embedding input exceeds max_texts or is not a nonempty list')
    # Reject oversized text before constructing the JSON request. The second
    # check includes UTF-8 and JSON escaping overhead in the actual wire body.
    if any(not isinstance(t, str) for t in texts):
        raise ValueError('embedding input must contain text strings')
    if sum(map(len, texts)) > limits['max_input_bytes']:
        raise ValueError('embedding input exceeds max_input_bytes')
    body = json.dumps({'input': texts}, ensure_ascii=False, separators=(',', ':')).encode()
    if len(body) > limits['max_input_bytes']:
        raise ValueError('embedding input exceeds max_input_bytes')
    async with asyncio.timeout(limits['timeout_s']):
        async with client.stream('POST', url, content=body,
                                 headers={'content-type': 'application/json', 'accept-encoding': 'identity'}) as response:
            if response.headers.get('content-encoding', 'identity').lower() != 'identity':
                raise ValueError('embedding response must use identity encoding')
            raw = bytearray()
            async for part in response.aiter_bytes():
                if len(raw) + len(part) > limits['max_response_bytes']:
                    raise ValueError('embedding response exceeds max_response_bytes')
                raw.extend(part)
            if response.status_code != 200:
                raise RuntimeError(f'the embedding model answered HTTP {response.status_code}')
            payload = json.loads(raw)
    data = payload.get('data') if isinstance(payload, dict) else None
    if (not isinstance(data, list) or len(data) != len(texts)
            or any(not isinstance(d, dict) or type(d.get('index')) is not int for d in data)
            or sorted(d['index'] for d in data) != list(range(len(texts)))):
        raise ValueError('embedding response must contain each input index exactly once')
    vectors = []
    for row in sorted(data, key=lambda d: d['index']):
        values = row.get('embedding')
        if (not isinstance(values, list) or len(values) != DIMENSIONS
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in values)):
            raise ValueError(f'embedding must contain {DIMENSIONS} finite numbers')
        vectors.append(values)
    return vectors
