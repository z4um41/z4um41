"""The actual runtime requires fresh API authority, including for builtin tools."""
import asyncio
import copy
from unittest.mock import Mock

import pytest

from inside.runtime import Inside
from agent_context import SelfDescription
from inside.extensions import definition_sha256
from tests.test_inside_turns import CFG, FakeBeing, FakeMatrix, FakeModel
from tests.harness.memory import MemoryAccess
from client.client import BeingClient


def raw(tmp_path):
    matrix, store = FakeMatrix(), FakeBeing()
    store.grants = []
    path = tmp_path/'self.json'
    SelfDescription(path, CFG['being'], 'inside').initialize('Fixture inside.')
    cfg = {**copy.deepcopy(CFG), 'self_file': str(path)}
    from tests.harness.notebook import provision
    cfg = provision(cfg, matrix)
    side = Inside(cfg, matrix, store, FakeModel([]), tmp_path/'state.json',
                  memory=MemoryAccess(matrix.user_id))
    return side


def grant(side, name):
    definition = next(t for t in side.tools if t['function']['name'] == name)
    return {'grant_id': 1, 'tool': name, 'definition_sha256': definition_sha256(definition)}


def test_configured_names_and_builtin_status_confer_no_authority(tmp_path):
    side = raw(tmp_path)
    assert 'update_self' in side.cfg['tool_grants']
    assert asyncio.run(side._available_tools([{'kind': 'matrix'}])) == []
    before = side.self_description.read()
    with pytest.raises(PermissionError):
        asyncio.run(side._tool('update_self', {'text': 'unauthorized'}, []))
    assert side.self_description.read() == before


def test_changed_definition_is_withheld_and_cannot_execute(tmp_path):
    side = raw(tmp_path)
    side.being.grants = [grant(side, 'update_self')]
    assert len(asyncio.run(side._available_tools([]))) == 1
    definition = next(t for t in side.tools if t['function']['name'] == 'update_self')
    definition['function']['description'] += ' Changed scope.'
    assert asyncio.run(side._available_tools([])) == []
    with pytest.raises(PermissionError):
        asyncio.run(side._tool('update_self', {'text': 'unauthorized'}, []))


def test_dispatch_reads_again_after_an_offer(tmp_path):
    side = raw(tmp_path)
    side.being.grants = [grant(side, 'update_self')]
    assert len(asyncio.run(side._available_tools([]))) == 1
    side.being.grants = []  # API filters revoked or expired grants at this read.
    with pytest.raises(PermissionError):
        asyncio.run(side._tool('update_self', {'text': 'unauthorized'}, []))


def test_grant_service_failure_never_uses_config_or_previous_offer(tmp_path):
    side = raw(tmp_path)
    side.being.grants = [grant(side, 'update_self')]
    assert len(asyncio.run(side._available_tools([]))) == 1
    side.being.tool_grants = Mock(side_effect=ConnectionError('grant store unavailable'))
    with pytest.raises(ConnectionError):
        asyncio.run(side._tool('update_self', {'text': 'unauthorized'}, []))


@pytest.mark.parametrize('bad', [None, ['update_self'], [{'grant_id': True, 'tool': 'update_self',
                                                       'definition_sha256': 'a'*64}],
                                [{'grant_id': 1, 'tool': 'update_self', 'definition_sha256': 'wrong'}]])
def test_malformed_grants_fail_closed(tmp_path, bad):
    side = raw(tmp_path)
    side.being.grants = bad
    # Bypass fixture's unprovisioned sentinel for the explicit malformed None case.
    side.being.tool_grants = Mock(return_value=bad)
    with pytest.raises(ValueError):
        asyncio.run(side._available_tools([]))


def test_unknown_tool_does_not_create_handler_and_duplicate_receipt_is_invalid(tmp_path):
    side = raw(tmp_path)
    side.being.grants = [{'grant_id': 2, 'tool': 'not_installed', 'definition_sha256': 'a'*64}]
    assert asyncio.run(side._available_tools([])) == []
    row = grant(side, 'update_self')
    side.being.grants = [row, row]
    with pytest.raises(ValueError):
        asyncio.run(side._available_tools([]))


def test_client_reads_authenticated_grant_endpoint():
    client = object.__new__(BeingClient)
    client._call = Mock(return_value={'grants': []})
    assert client.tool_grants() == []
    client._call.assert_called_once_with('GET', '/tool-grants')
