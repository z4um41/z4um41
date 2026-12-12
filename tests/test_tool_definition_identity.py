"""An owner grant binds the entire declaration, independent of mapping order."""
import copy
import hashlib

import pytest

from inside.extensions import definition_sha256


DECLARATION = {'type': 'function', 'function': {
    'name': 'echo', 'description': 'ЗАУМ', 'parameters': {'type': 'object'}}}


def test_pinned_wire_encoding_and_object_order():
    wire = ('{"function":{"description":"ЗАУМ","name":"echo",'
            '"parameters":{"type":"object"}},"type":"function"}').encode('utf-8')
    reordered = {'function': dict(reversed(list(DECLARATION['function'].items()))),
                 'type': 'function'}
    assert definition_sha256(DECLARATION) == hashlib.sha256(wire).hexdigest()
    assert definition_sha256(reordered) == definition_sha256(DECLARATION)


@pytest.mark.parametrize('change', ['name', 'description', 'parameters', 'extra'])
def test_any_declared_change_requires_new_grant(change):
    changed = copy.deepcopy(DECLARATION)
    if change == 'parameters':
        changed['function'][change]['additionalProperties'] = False
    elif change == 'extra':
        changed['strict'] = True
    else:
        changed['function'][change] += ' changed'
    assert definition_sha256(changed) != definition_sha256(DECLARATION)


def test_array_order_is_preserved_and_input_not_mutated():
    original = copy.deepcopy(DECLARATION)
    original['function']['parameters']['required'] = ['a', 'b']
    saved = copy.deepcopy(original)
    digest = definition_sha256(original)
    assert original == saved
    original['function']['parameters']['required'].reverse()
    assert definition_sha256(original) != digest


@pytest.mark.parametrize('value', [float('nan'), float('inf'), (1, 2), {1: 'one'}, {1, 2}])
def test_non_json_or_ambiguous_values_refused(value):
    changed = copy.deepcopy(DECLARATION)
    changed['function']['parameters']['default'] = value
    with pytest.raises(ValueError):
        definition_sha256(changed)


def test_malformed_definition_refused():
    with pytest.raises(ValueError):
        definition_sha256({'type': 'function', 'function': {'name': 'echo'}})


def test_finite_fractional_schema_constraints_supported():
    changed = copy.deepcopy(DECLARATION)
    changed['function']['parameters']['minimum'] = 0.125
    assert len(definition_sha256(changed)) == 64
