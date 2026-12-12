"""A mock chat host: an OpenAI-style POST /v1/chat/completions that never calls out (#134).

ЗАУМ rehearses each being end to end before paid inference: the model API reaches this host as the chat host
`mock` in installation.json, through the same pointer, fit, allowance, owned-route and envelope path a live call
takes, recorded at $0. The ordinary endpoint is text only, so no ordinary rehearsal can take a tool action.
The separate /e2e endpoint emits the acceptance fixture’s search_memory and conversation-birth actions.
The answer is a function of the request alone: the same request always gets the same answer.
"""
from __future__ import annotations

import hashlib
import json

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

SHOWN = 240  # characters of the last message quoted back


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(p.get("text", f"[{p.get('type')}]") for p in content if isinstance(p, dict))
    return ""


def answer(request: dict) -> dict:
    """The completion for one request, or a ValueError naming what the request lacks."""
    model, messages = request.get("model"), request.get("messages")
    if not isinstance(model, str) or not model:
        raise ValueError("model must be named")
    if not isinstance(messages, list) or not messages or not all(isinstance(m, dict) for m in messages):
        raise ValueError("messages must be a non-empty list of messages")
    last = messages[-1]
    said = " ".join(_text(last.get("content")).split())
    tools = [t.get("function", {}).get("name") for t in request.get("tools") or [] if isinstance(t, dict)]
    content = (f"[mock inference: {model}] I received {len(messages)} messages and {len(tools)} tools"
               + (f" ({', '.join(n for n in tools if n)})" if tools else "")
               + f". The last is from {last.get('role')}: \"{said[:SHOWN]}{'…' if len(said) > SHOWN else ''}\" "
               "This is a rehearsal answer; no model read it.")
    digest = hashlib.sha256(json.dumps(request, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    prompt_chars = sum(len(_text(m.get("content"))) for m in messages)
    return {"id": f"mock-{digest[:24]}", "object": "chat.completion", "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            # Characters over four: an estimate, recorded as usage like any host's count, and priced at $0.
            "usage": {"prompt_tokens": prompt_chars // 4, "completion_tokens": len(content) // 4,
                      "total_tokens": prompt_chars // 4 + len(content) // 4}}


def tool_answer(request):
    result = answer(request)
    tools = [t['function']['name'] for t in request.get('tools') or []]
    child_tools = set(tools) in ({'send_matrix'}, {'send_matrix', 'update_gate'})
    if tools and not child_tools and (set(tools) - {'update_gate'}) not in ({'search_memory'}, {'search_memory', 'birth_being'}, {'search_memory', 'birth_being', 'send_matrix'}):
        raise ValueError('Tool acceptance host requires search_memory and optionally birth_being')
    # The inside renders saved tool results in its four-field context, not as
    # OpenAI tool-role messages. Detect the current turn's explicit result field.
    contexts = []
    for message in request['messages']:
        try:
            value = json.loads(_text(message.get('content')))
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict) and 'results' in value:
            contexts.append(value)
    if tools and len(contexts) != 1:
        raise ValueError('Tool acceptance host requires one four-field context')
    if child_tools:
        context = contexts[0]
        if context['situation']['identity']['being'] != 'e2e_child':
            raise ValueError('Child acceptance is restricted to e2e_child')
        wake = context['situation']['incoming'][0]
        if context['results'] or wake['body'].startswith('SILENCE '):
            result['choices'][0]['message']['content'] = 'Acceptance silence'
            return result
        elif wake['body'].startswith('REPLY '):
            name, args = 'send_matrix', {'room_id': wake['room_id'], 'reply_to': wake['event_id'],
                                        'text': 'Child reply '+wake['body'][6:]}
            if wake.get('thread'):
                args['thread'] = wake['thread']
        else:
            raise ValueError('Child acceptance expects REPLY or SILENCE')
        result['choices'][0] = {'index': 0, 'finish_reason': 'tool_calls', 'message': {
            'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'child-'+name, 'type': 'function',
                'function': {'name': name, 'arguments': json.dumps(args)}}]}}
        return result
    if 'send_matrix' in tools:
        wake = contexts[0]['situation']['incoming'][0]
        fixture = json.loads(wake['body'])
        if fixture.get('notebook_probe'):
            if not contexts[0]['results']:
                room = contexts[0]['situation']['turn']['kept']['notebook']['room_id']
                args = {'query': 'Where does the purple bird nest? ' + fixture['notebook_probe'],
                        'count': 8, 'scope': {'room_id': room}}
                result['choices'][0] = {'index': 0, 'finish_reason': 'tool_calls', 'message': {
                    'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'notebook-search',
                    'type': 'function', 'function': {'name': 'search_memory', 'arguments': json.dumps(args)}}]}}
            else:
                result['choices'][0]['message']['content'] = 'Notebook recall checked.'
            return result
        if any(item['tool'] == 'send_matrix' for item in contexts[0]['results']):
            result['choices'][0]['message']['content'] = 'Notebook ' + fixture['acceptance'] + ': violet herons nest in the copper observatory.'
            return result
    if tools and not any(c['results'] for c in contexts):
        incoming = contexts[0]['situation']['incoming']
        if len(incoming) != 1 or incoming[0]['kind'] != 'dialogue':
            raise ValueError('Tool acceptance requires one pair-room wake')
        wake = incoming[0]
        arguments = {'query': wake['body'], 'count': 8, 'scope': {'room_id': wake['room_id']}}
        result['choices'][0] = {'index': 0, 'finish_reason': 'tool_calls', 'message': {
            'role': 'assistant', 'content': None, 'tool_calls': [{
                'id': 'e2e-search-memory', 'type': 'function', 'function': {
                    'name': 'search_memory', 'arguments': json.dumps(arguments)}}]}}
    if tools and 'birth_being' in tools and not any(c['results'] for c in contexts):
        wake = contexts[0]['situation']['incoming'][0]
        fixture = json.loads(wake['body'])
        birth = fixture['birth_request']
        if birth is None:
            birth = {'operation': 'e2e-child-process-birth', 'being': 'e2e_child', 'parent': 'e2e_inside',
                'conversation': {'room_id': wake['room_id'], 'event_id': wake['event_id']}}
        result['choices'][0]['message']['tool_calls'].append({
            'id': 'e2e-birth-being', 'type': 'function',
            'function': {'name': 'birth_being', 'arguments': json.dumps(birth)}})
    if tools and 'send_matrix' in tools and contexts[0]['results'] and not any(
            item['tool'] == 'send_matrix' for item in contexts[0]['results']):
        wake = contexts[0]['situation']['incoming'][0]
        arguments = {'room_id': wake['room_id'], 'reply_to': wake['event_id'],
                     'text': result['choices'][0]['message']['content']}
        if wake.get('thread'):
            arguments['thread'] = wake['thread']
        result['choices'][0] = {'index': 0, 'finish_reason': 'tool_calls', 'message': {
            'role': 'assistant', 'content': None, 'tool_calls': [{
                'id': 'e2e-send-matrix', 'type': 'function', 'function': {
                    'name': 'send_matrix', 'arguments': json.dumps(arguments)}}]}}
    return result


async def completions(request: Request):
    try:
        body = json.loads(await request.body())
    except json.JSONDecodeError as e:
        return JSONResponse({"error": {"message": f"body is not JSON: {e}"}}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": {"message": "body must be a JSON object"}}, status_code=400)
    try:
        return JSONResponse(tool_answer(body) if request.url.path == '/e2e/chat/completions' else answer(body))
    except ValueError as e:
        return JSONResponse({"error": {"message": str(e)}}, status_code=400)


app = Starlette(routes=[Route("/v1/chat/completions", completions, methods=["POST"]),
                        Route("/e2e/chat/completions", completions, methods=["POST"])])
