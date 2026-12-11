"""Persist a model-service budget refusal in existing work history; never invent authority."""
import copy
import asyncio
import agent_context
import json
import work_stops

from client.client import AllowanceRefused


def saved_refusal(work):
    step = work_stops.entry(work, 'allowance_refused')
    return copy.deepcopy(step['allowance_refused']) if step is not None else None


def check_work(work):
    body = saved_refusal(work)
    if body is not None:
        raise AllowanceRefused('This work already stopped on its allowance; inspect before starting new work', body)


async def stop(work, record, error, save, report=None, notices=None):
    body = copy.deepcopy(error.body)
    if saved_refusal(work) is None:
        entry = {'allowance_refused': body}
        if report is not None:
            entry['budget_report'] = report
        if notices is not None:
            entry['owner_notices'] = notices
        await save(work, record, [], [entry])
    record['error'] = f'AllowanceRefused: {error}'
    record['note'] = json.dumps({'resource_stop': body, 'findings': 'Earlier tool results remain in this work history'},
                              ensure_ascii=False)


def report_for(work, messages, body, fragment_chars):
    """Stable, persisted report parts; fragments concatenate into the exact JSON report."""
    step = work_stops.entry(work, 'allowance_refused')
    if step is not None and 'budget_report' in step:
        return copy.deepcopy(step['budget_report'])
    requests = [e['event_id'] for e in work['events'] if e['kind'] == 'dialogue']
    calls = {c['id']: c['function'] for m in messages if m['role'] == 'assistant'
             for c in m.get('tool_calls', [])}
    results = [{'invocation_id': m['tool_call_id'], 'call': calls[m['tool_call_id']],
                'status': m.get('status', 'unknown'), 'output': m['content']}
               for m in messages if m['role'] == 'tool']
    payload = json.dumps({'work_id': work['id'], 'resource_stop': body, 'request_event_ids': requests,
                          'results': results}, ensure_ascii=True, sort_keys=True)
    fragments = [payload[i:i + fragment_chars] for i in range(0, len(payload), fragment_chars)]
    return {'reply_to': requests[0] if len(requests) == 1 else None,
            'parts': [json.dumps({'type': 'outside_budget_stop', 'work_id': work['id'],
                                 'part': i + 1, 'parts': len(fragments), 'fragment': fragment}, ensure_ascii=True)
                      for i, fragment in enumerate(fragments)]}


async def with_quote(model, context, max_tokens):
    """Quote the current context without its previous quote; dispatch independently reserves again."""
    prepared = copy.deepcopy(context)
    prepared['situation'].pop('funding', None)
    quote = await asyncio.to_thread(model.quote, agent_context.messages(prepared), prepared['tools'],
                                    max_tokens=max_tokens)
    if not isinstance(quote, dict) or not isinstance(quote.get('quotes'), list) or not isinstance(quote.get('allowance'), dict):
        raise ValueError('model quote must contain route quotes and the governing allowance')
    prepared['situation']['funding'] = {
        'source': 'Authenticated model API /quote',
        'scope': 'installation envelope', 'quote': quote,
        'accounting': 'Informational quote before adding this field. The model API reserves the final serialized request independently at chat dispatch.'}
    return prepared


def owner_notices(work, owner, being):
    """Only direct requests from the configured owner receive a runtime stop notice."""
    if not isinstance(owner, str) or not owner.startswith("@"):
        raise ValueError("owner notice requires the configured Matrix owner ID")
    step = work_stops.entry(work, 'allowance_refused')
    if step is not None and 'owner_notices' in step:
        return copy.deepcopy(step['owner_notices'])
    targets = {}
    for event in work['events']:
        if event['kind'] == 'matrix' and event.get('sender') == owner:
            targets[(event['room_id'], event.get('thread'))] = event
    body = (f"{being}: the model allowance refused this request, so work {work['id']} is stopped. "
            "Its findings and exact refusal are saved for inspection. "
            "This is a runtime notice, sent without a model call.")
    return [{'owner': owner, 'room_id': event['room_id'], 'reply_to': event['event_id'],
             'thread': event.get('thread'), 'body': body} for event in targets.values()]
