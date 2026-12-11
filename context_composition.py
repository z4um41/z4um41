"""Fit owned four-field context by replacing saved output with retrievable sources.

compose performs no inference, text slicing or storage mutation. prepare can
request funded source-linked history summaries when raw history prevents fit.
The API independently measures the final request before dispatch.
"""
import work_stops
import copy
import json

import agent_context
from context_window import ContextOverflow


def compose(context, counter, max_tokens):
    current = copy.deepcopy(context)
    # Validate before considering reductions.
    agent_context.messages(current)
    names = {t['function']['name'] for t in current['tools']}
    reductions = []

    def measure(value):
        return counter.measure({'messages': agent_context.messages(value), 'tools': value['tools'],
                                'max_tokens': max_tokens})

    measured = measure(current)
    if measured['fits']:
        return {'context': current, 'accounting': measured, 'reductions': reductions}
    if 'read_work_result' not in names:
        raise ContextOverflow(measured)

    # Retain the newest retrieval page so the next model round can actually read
    # what it requested. Earlier pages remain in saved work like any tool result.
    pages = [i for i, r in enumerate(current['results']) if r['tool'] == 'read_work_result']
    keep = pages[-1] if pages else None
    candidates = sorted(range(len(current['results'])),
                        key=lambda i: len(json.dumps(current['results'][i]['output'], ensure_ascii=False)), reverse=True)
    for index in candidates:
        result = current['results'][index]
        source = result.get('source')
        if index == keep or not isinstance(source, dict) or set(source) != {'work_id', 'invocation_id', 'sha256'}:
            continue
        if source['invocation_id'] != result['invocation_id']:
            raise ValueError('result source names a different invocation')
        candidate = copy.deepcopy(current)
        candidate['results'][index]['output'] = {
            'stored_result': source, 'read_with': 'read_work_result',
            'notice': 'Complete output retained in saved work; request pages with this source, offset and count.'}
        after = measure(candidate)
        # Source metadata can be bigger than small outputs. Never grow context.
        if after['input_tokens'] >= measured['input_tokens']:
            continue
        current, measured = candidate, after
        reductions.append({'kind': 'saved_tool_output', 'source': copy.deepcopy(source)})
        if measured['fits']:
            return {'context': current, 'accounting': measured, 'reductions': reductions}
    raise ContextOverflow(measured)


class QuotedCounter:
    """Measure through the authenticated model API without provider inference.

    Pick a fitting route if one exists, otherwise the first measurable route.
    Keep that route for reduction comparisons: token counts from distinct
    tokenizers are never compared as though they shared one window.
    """
    def __init__(self, model):
        self.model, self.route = model, None

    def measure(self, payload):
        from client.client import RequestUnfit
        response = self.model.quote(payload['messages'], payload['tools'], max_tokens=payload['max_tokens'])
        entries = response['quotes']
        measured = [e for e in entries if isinstance(e.get('fit'), dict)]
        if self.route is None:
            candidates = [e for e in measured if e['fit']['fits']] or measured
            if candidates:
                self.route = candidates[0]['route']
        selected = next((e for e in measured if e['route'] == self.route), None)
        if selected is None:
            raise RequestUnfit('No measurement available for context composition', {'unfit': True, 'attempts': entries})
        accounting = selected['fit']
        if accounting['route'] != self.route:
            raise ValueError('quote measurement belongs to a different route')
        return accounting


async def prepare(model, context, max_tokens, history=None):
    import asyncio
    import funding
    from client.client import RequestUnfit
    current, reductions = context, []
    try:
        while True:
            quoted = await funding.with_quote(model, current, max_tokens)
            try:
                prepared = await asyncio.to_thread(compose, quoted, QuotedCounter(model), max_tokens)
            except ContextOverflow:
                from history.pressure import coarsen
                reduced = await coarsen(current, history) if history is not None else None
                if reduced is None:
                    raise
                reductions.append({'kind': 'conversation_history', 'source': 'persisted summary covers'})
                current = reduced
                continue
            reductions.extend(prepared['reductions'])
            if not prepared['reductions']:
                prepared['reductions'] = reductions
                return prepared
            # Requote only after a real reduction, with the old quote removed.
            # Each result becomes a source reference at most once, so progress
            # is bounded by the number of retrievable results, not a retry loop.
            current = prepared['context']
    except ContextOverflow as error:
        raise RequestUnfit('Context cannot fit without removing protected or unretrievable content',
                           {'unfit': True, 'attempts': [{'route': error.accounting['route'],
                             'unfit': 'overflow', 'fit': error.accounting}]}) from error


def check_work(work):
    from client.client import RequestUnfit
    step = work_stops.entry(work, 'context_unfit')
    if step is not None:
        raise RequestUnfit('Work stopped with an unfit context; inspect before starting new work', step['context_unfit'])


async def stop(work, record, error, save):
    if work_stops.entry(work, 'context_unfit') is None:
        await save(work, record, [], [{'context_unfit': copy.deepcopy(error.body)}])
    record['error'] = f'RequestUnfit: {error}'
    record['note'] = json.dumps({'context_unfit': error.body, 'saved_work': work['id']}, ensure_ascii=False)
