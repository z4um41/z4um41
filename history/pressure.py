"""One source-preserving history reduction when assembled chat context overflows."""
import asyncio
import copy
import json

from history.sources import scope_for


async def coarsen(context, layers):
    names = {tool['function']['name'] for tool in context['tools']}
    if not names.intersection({'search_memory', 'read_dialogue'}):
        return None
    candidates = []
    for index, window in enumerate(context['situation'].get('conversations', [])):
        # Legacy session windows don't have the Matrix expansion tool contract.
        counts = {}
        for summary in window.get('summaries', []):
            counts[summary['level']] = counts.get(summary['level'], 0) + 1
        if not window.get('room_id') or (len(window.get('recent', [])) < 2 and not any(n >= 2 for n in counts.values())):
            continue
        if window.get('scope') != scope_for(window['room_id'], window.get('thread')):
            raise ValueError('conversation scope does not match its Matrix room/thread')
        candidates.append((len(json.dumps([window.get('recent', []), window.get('summaries', [])], ensure_ascii=False)), index))
    if not candidates:
        return None
    _, index = max(candidates)
    reduced = copy.deepcopy(context)
    window = reduced['situation']['conversations'][index]
    reduce_window = layers.coarsen if len(window['recent']) >= 2 else layers.coarsen_summaries
    window['summaries'], window['recent'] = await asyncio.to_thread(reduce_window, window['scope'],
                                                                  window['summaries'], window['recent'])
    return reduced
