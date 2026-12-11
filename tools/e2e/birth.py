"""Verify birth made by the inside's tool; this observer never posts a birth."""
import httpx


def tool_request(request):
    return {k: v for k, v in request.items() if k != 'outside_identity' and not (k == 'run_mode' and v == 'always')}


def existing_request(origin, token):
    with httpx.Client(base_url=origin, headers={'Authorization': 'Bearer ' + token}, timeout=30, trust_env=False) as http:
        previous = http.get('/v1/beings/e2e_child/birth')
        if previous.status_code == 404:
            return None
        previous.raise_for_status()
        return tool_request(previous.json()['request'])


def acceptance(origin, token, room, request, tool_result):
    with httpx.Client(base_url=origin, headers={'Authorization': 'Bearer ' + token}, timeout=30, trust_env=False) as http:
        record = http.get('/v1/beings/e2e_child/birth')
        record.raise_for_status()
        saved = record.json()
    if (saved['state'] != 'registered' or saved['result'] != tool_result
            or saved['parent'] != 'e2e_inside' or saved['actor'] != 'inside:@zaum-e2e-inside:zaum.ai'
            or saved['provenance']['room_id'] != room
            or tool_request(saved['request']) != request
            or saved['provenance']['event_id'] != request['conversation']['event_id']):
        raise ValueError('Inside birth tool result differs from the durable birth')
    return tool_result
