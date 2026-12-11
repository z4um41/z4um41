"""Explicit output allowances for owned reference model calls; not a spending authorization."""
import copy


def outputs(config):
    value = config['max_output_tokens']
    if not isinstance(value, dict) or set(value) != {'chat', 'summary'}:
        raise ValueError('max_output_tokens must configure chat and summary')
    if any(type(n) is not int or n <= 0 for n in value.values()):
        raise ValueError('max_output_tokens values must be positive integers')
    return copy.deepcopy(value)
