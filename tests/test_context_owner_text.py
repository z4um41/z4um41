"""Old private configuration cannot restore static owner quotations to prompts."""
import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
import runtime_config
from tests.test_inside_turns import CFG, FakeMatrix, FakeBeing, FakeModel
from tests.harness.grants import provision_inside
from tests.harness.memory import MemoryAccess
from agent_context import SelfDescription


SECRET = 'OWNER_QUOTE_AND_ANECDOTE_SENTINEL'


def installation_with_old_quotes(monkeypatch):
    value=deepcopy(runtime_config.installation())
    value['said_to_all']=[{'said_by':'owner','on':'old','words':SECRET,'an_instance':SECRET}]
    value['center']['biography']=SECRET
    value['purpose']={'text':SECRET,'said_by':'owner','on':'old'}
    monkeypatch.setattr(runtime_config,'installation',lambda:value)
    return value


def test_inside_projects_only_center_identity_even_from_old_config(tmp_path,monkeypatch):
    installation=installation_with_old_quotes(monkeypatch)
    path=tmp_path/'installation.json';path.write_text(json.dumps(installation))
    cfg=deepcopy(CFG);cfg['installation_file']=str(path);cfg['self_file']=str(tmp_path/'self.json')
    origin=tmp_path/'origin.md';origin.write_text(SECRET);cfg['origin_file']=str(origin)
    SelfDescription(tmp_path/'self.json',cfg['being'],'inside').initialize('own description')
    matrix=FakeMatrix()
    side=provision_inside(cfg,matrix,FakeBeing(),FakeModel([]),tmp_path/'state.json',memory=MemoryAccess(matrix.user_id))
    facts=asyncio.run(side._context())
    assert facts['installation']['center']=={k:installation['center'][k] for k in ('name','matrix_id')}
    assert 'owner_messages' not in facts and 'origin' not in facts and SECRET not in json.dumps(facts)
    side.cfg['origin']={'source':'conversation birth','text':'recorded message provenance'}
    assert asyncio.run(side._context())['origin']==side.cfg['origin']
