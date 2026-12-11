"""Interpret stop authority returned by the authenticated being API, not agent history."""
import re

KINDS = ('allowance_refused', 'context_unfit')


def active(work):
    """Return the latest uncleared (position, step), preserving all historical steps."""
    stops = [(i, step) for i, step in enumerate(work['steps'], 1)
             if any(kind in step for kind in KINDS)]
    if not stops:
        return None
    position, step = stops[-1]
    kinds = [kind for kind in KINDS if kind in step]
    receipt, latest = work.get('recovery'), work.get('latest_stop')
    if isinstance(receipt, dict) and isinstance(latest, dict) and len(kinds) == 1:
        kind = kinds[0]
        digest = latest.get('sha256')
        if (isinstance(digest, str) and re.fullmatch('[0-9a-f]{64}', digest)
                and type(receipt.get('receipt')) is int and receipt['receipt'] > 0
                and type(latest.get('position')) is int and latest['position'] == position
                and type(receipt.get('stop_position')) is int and receipt['stop_position'] == position
                and latest.get('kind') == receipt.get('stop_kind') == kind
                and receipt.get('stop_sha256') == digest):
            return None
    return position, step


def entry(work, kind):
    stop = active(work)
    return stop[1] if stop is not None and kind in stop[1] else None


def report_suffix(work, record):
    """Keep the first budget stop's legacy send IDs; later stops have distinct IDs."""
    steps = work['steps'] + record['steps']
    positions = [i for i, step in enumerate(steps, 1) if 'allowance_refused' in step]
    if not positions:
        raise ValueError('budget report requires a persisted stop')
    return '' if len(positions) == 1 else f'-stop-{positions[-1]}'
