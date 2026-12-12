"""Explicit in-memory admission receipts for offline runtime scenarios.

This simulates the model API contract; it proves no production allowance policy.
The real ledger's role/concurrency/expiry tests remain independently required.
"""
import copy


def admit_tool(self, kind, longest_s, operation, **authority):
    if not hasattr(self, '_tool_ledger'):
        self._tool_ledger = {}
    request = (kind, longest_s, authority)
    if operation in self._tool_ledger:
        row = self._tool_ledger[operation]
        if row['request'] != request:
            raise ValueError('fixture admission replay changed request')
    else:
        row = {'admission': len(self._tool_ledger)+1, 'kind': kind, 'seconds': longest_s,
               'state':'admitted', 'request': copy.deepcopy(request)}
        self._tool_ledger[operation] = row
    return copy.deepcopy(row)


def start_tool(self, admission):
    row = next(r for r in self._tool_ledger.values() if r['admission'] == admission)
    if row['state'] != 'admitted':
        raise ValueError('fixture admission already started')
    row['state'] = 'started'
    return copy.deepcopy(row)


def finish_tool(self, admission, outcome, usd=None):
    row = next(r for r in self._tool_ledger.values() if r['admission'] == admission)
    target = 'finished' if outcome == 'known' else 'uncertain'
    if row['state'] not in ('started', target):
        raise ValueError('fixture settlement conflicts with existing state')
    row['state'] = target
    return copy.deepcopy(row)
