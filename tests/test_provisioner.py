"""Registration retries never reissue credentials or let the API choose host commands."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from provisioner.main import Host
from api.birth import Birth
from tests.test_conversation_birth import BODY


@pytest.fixture
def host(tmp_path, monkeypatch):
    token=tmp_path/'registration-token'
    token.write_text('host-only-token')
    cfg={'state_directory':str(tmp_path/'state'),'server_name':'test','homeserver':'https://matrix.test',
         'registration_token_file':str(token),'request_timeout_s':2,'zaum_api':'http://api'}
    Path(cfg['state_directory']).mkdir()
    host=Host(cfg)
    monkeypatch.setattr(host,'account',lambda being:(1234,1234))
    monkeypatch.setattr(os,'chown',lambda *args:None)
    monkeypatch.setattr(os,'fchown',lambda *args:None)
    return host


def transport(host, monkeypatch, lost=False):
    calls=[]
    real=httpx.Client
    def handle(request):
        body=json.loads(request.content); calls.append(body)
        if 'auth' not in body:
            return httpx.Response(401,json={'session':'uia','flows':[{'stages':['m.login.registration_token']}]})
        assert body['auth']['token']=='host-only-token'
        assert body['username']=='zaum-child-child'
        if lost:
            raise httpx.ReadError('response lost')
        return httpx.Response(200,json={'user_id':'@zaum-child-child:test','access_token':'child-secret'})
    monkeypatch.setattr(httpx,'Client',lambda **kwargs:real(**kwargs,transport=httpx.MockTransport(handle)))
    return calls


def test_register_once_private_secret_no_credential_receipt(host, monkeypatch):
    calls=transport(host,monkeypatch)
    result=host.register('child','birth')
    assert result=={'inside':'@zaum-child-child:test'}
    assert host.register('child','birth')==result and len(calls)==2
    secret=host.root/'child/secret/matrix-token'
    assert secret.read_text()=='child-secret\n' and secret.stat().st_mode & 0o777==0o640
    assert (host.root/'child/secret').stat().st_mode & 0o777==0o750
    job=(host.root/'child/job.json').read_text()
    assert 'child-secret' not in job and calls[0]['password'] not in job
    with pytest.raises(ValueError,match='Conflicting'):
        host.register('child','different')


def test_lost_registration_ack_blocks_reissue(host, monkeypatch):
    calls=transport(host,monkeypatch,lost=True)
    with pytest.raises(httpx.ReadError): host.register('child','birth')
    with pytest.raises(RuntimeError,match='Ambiguous'): host.register('child','birth')
    assert len(calls)==2
    assert not (host.root/'child/secret/matrix-token').exists()


def test_start_uses_own_identity_only_and_reuses_running_process(host,monkeypatch):
    transport(host,monkeypatch);host.register('child','birth')
    seen=[]
    def run(*args):
        seen.append(args)
        if args[:2]==('docker','inspect'):
            return json.dumps([{'Id':'container','Config':{'Image':'zaum-api:'+'a'*40,'User':'1234:1234'},'State':{'Running':True}}])
        return ''
    monkeypatch.setattr(host,'run',run)
    assert host.start('child','birth')['container_id']=='container'
    compose=json.loads((host.root/'child/compose.json').read_text())['services']['inside']
    assert compose['entrypoint']==['python','-m','inside.child']
    assert compose['user']=='1234:1234' and len(compose['volumes'])==1
    assert compose['volumes'][0].startswith(str(host.root/'child/secret'))
    assert 'spire' not in json.dumps(compose) and 'postgres' not in json.dumps(compose)
    assert host.start('child','birth')['container_id']=='container'
    assert len([s for s in seen if s[:2]==('docker','compose')])==1
    monkeypatch.setattr(host,'run',lambda *a:json.dumps([{'Id':'container','Config':{'Image':'zaum-api:'+'a'*40,'User':'1234:1234'},'State':{'Running':False}}]))
    with pytest.raises(RuntimeError,match='stopped'):host.start('child','birth')


@pytest.mark.parametrize('mode',['on-demand','cron','event','',None,False,1])
def test_only_always_is_accepted(mode):
    with pytest.raises(ValueError): Birth.model_validate({**BODY,'run_mode':mode})
    assert Birth.model_validate(BODY).run_mode=='always'


def test_child_notebook_grant_never_authorizes_another_side_or_being(tmp_path):
    import asyncio
    from unittest.mock import AsyncMock
    from apis.memory.app import authorized_rooms
    memory=SimpleNamespace(beings=tmp_path,shared_rooms={
        'child':{'matrix_id':'@child:test','rooms':['!pair:test','!parent:test','#notebook:test']}},
        rooms_of=AsyncMock(return_value={'!pair:test':'pair','!parent:test':'parent','!notebook:test':'notes'}),
        get=AsyncMock(return_value={'room_id':'!notebook:test'}))
    async def run():
        assert (await authorized_rooms(memory,'child','inside',matrix_id='@child:test'))[1]['!notebook:test']=='notes'
        for being,side,identity in [('child','outside','@outside:test'),('other','inside','@other:test'),('child','inside','@other:test')]:
            result=await authorized_rooms(memory,being,side,matrix_id=identity)
            assert not isinstance(result,tuple) and result.status_code in (403,503)
    asyncio.run(run())


@pytest.mark.parametrize('uid,body,accepted',[
    (123,{'action':'register','being':'child','operation':'birth'},True),
    (0,{'action':'register','being':'child','operation':'birth'},False),
    (123,{'action':'exec','being':'child','operation':'birth'},False),
    (123,{'action':'start','being':'../child','operation':'birth'},False),
    (123,{'action':'register','being':'child','operation':'birth','image':'attacker'},False),
])
def test_socket_accepts_only_api_uid_and_fixed_birth_messages(host,monkeypatch,uid,body,accepted):
    import asyncio
    import socket
    import struct
    from unittest.mock import AsyncMock
    host.cfg.update(api_uid=123)
    monkeypatch.setattr(socket,'SO_PEERCRED',17,raising=False)
    reader=SimpleNamespace(readline=AsyncMock(return_value=(json.dumps(body)+'\n').encode()))
    writer=SimpleNamespace(get_extra_info=lambda name:SimpleNamespace(getsockopt=lambda *a:struct.pack('3i',42,uid,123)),
        write=Mock(),drain=AsyncMock(),close=Mock(),wait_closed=AsyncMock())
    monkeypatch.setattr(host,'register',Mock(return_value={'inside':'@zaum-child-child:test'}))
    asyncio.run(host.handle(reader,writer))
    assert json.loads(writer.write.call_args.args[0])['ok'] is accepted
    assert host.register.called is accepted


def test_restart_keeps_directory_and_replaces_socket_for_dispatch(monkeypatch, request):
    """The mount target survives; a second serve accepts the same fixed dispatch."""
    import asyncio
    from contextlib import suppress
    import provisioner.main as provisioner
    from api.provisioner import Provisioner, Settings

    unit = Path('deploy/child-process/zaum-provisioner.service').read_text()
    assert 'RuntimeDirectoryPreserve=yes\n' in unit
    assert 'Restart=no\n' in unit
    import tempfile
    temporary = tempfile.TemporaryDirectory(prefix='zp-', dir='/tmp')
    request.addfinalizer(temporary.cleanup)
    directory = Path(temporary.name)
    original_inode = directory.stat().st_ino
    path = directory / 'birth.sock'
    received = []

    async def handle(reader, writer):
        received.append(json.loads(await reader.readline()))
        writer.write(b'{"ok":true,"result":{"inside":"@zaum-child-child:test"}}\n')
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    monkeypatch.setattr(provisioner, 'Host', lambda cfg: SimpleNamespace(handle=handle))
    monkeypatch.setattr(os, 'chown', lambda *args: None)

    async def check():
        client = Provisioner(Settings(socket=str(path), timeout_s=2))
        for _ in range(2):
            task = asyncio.create_task(provisioner.serve({'socket': str(path), 'api_gid': os.getgid()}))
            try:
                # serve replaces the stale socket before yielding in start_unix_server.
                await asyncio.sleep(0)
                for attempt in range(100):
                    if task.done():
                        await task
                    try:
                        reader, writer = await asyncio.open_unix_connection(path)
                    except (FileNotFoundError, ConnectionRefusedError):
                        await asyncio.sleep(.01)
                        continue
                    writer.write(b'{"action":"register","being":"child","operation":"birth"}\n')
                    await writer.drain()
                    assert json.loads(await reader.readline())['ok']
                    writer.close()
                    await writer.wait_closed()
                    break
                else:
                    raise AssertionError('Provisioner socket did not become ready')
                assert await client.call('register', 'child', 'birth') == {'inside': '@zaum-child-child:test'}
                assert directory.stat().st_ino == original_inode
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        assert received == [{'action': 'register', 'being': 'child', 'operation': 'birth'}] * 4
    asyncio.run(check())


def test_child_can_read_its_secret_under_the_unit_umask(host, monkeypatch):
    """The unit sets UMask=0077; the secret directory and files must still be group-readable."""
    transport(host, monkeypatch)
    previous = os.umask(0o077)
    try:
        host.register('child', 'operation')
    finally:
        os.umask(previous)
    secret = host.root/'child/secret'
    assert secret.stat().st_mode & 0o777 == 0o750
    assert (secret/'matrix-token').stat().st_mode & 0o777 == 0o640
