"""Disposable outside-only AS: provisioner registers, each account joins as itself."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
from api.birth import MatrixBirth
from api.dialogue import Dialogue, Settings
from tests.being_registry_fixture import StaticRegistry
from provisioner.main import Host


@pytest.mark.skipif('ZAUM_CHILD_TEST_ORIGIN' not in os.environ, reason='requires disposable Tuwunel')
def test_ordinary_birth_handoff_before_join_and_no_as_inside_authority(tmp_path, monkeypatch):
    origin=os.environ['ZAUM_CHILD_TEST_ORIGIN']
    registration=tmp_path/'registration-token'; registration.write_text(os.environ['ZAUM_CHILD_REGISTRATION_TOKEN'])
    host=Host({'state_directory':str(tmp_path),'server_name':'child.test','homeserver':origin,
        'registration_token_file':str(registration),'request_timeout_s':10})
    monkeypatch.setattr(host,'account',lambda being:({'child':10001,'parent':10002,'indexer':10003}[being],)*2)
    host.register('child','birth');host.register('parent','parent');host.register('indexer','indexer')
    # A mounted secret directory is traversed from its own root; verify its DAC
    # boundary with real separate Linux UIDs, even with both directory FDs known.
    own_fd=os.open(tmp_path/'child/secret',os.O_RDONLY|os.O_DIRECTORY)
    other_fd=os.open(tmp_path/'parent/secret',os.O_RDONLY|os.O_DIRECTORY)
    try:
        subprocess.run([sys.executable,'-c',
            "import os,sys; os.setgroups([]); os.setgid(10001); os.setuid(10001); "
            "f=os.open('matrix-token',os.O_RDONLY,dir_fd=int(sys.argv[1])); assert os.read(f,4096); os.close(f)\n"
            "try: os.open('matrix-token',os.O_RDONLY,dir_fd=int(sys.argv[2]))\n"
            "except PermissionError: pass\nelse: raise AssertionError('other inside secret is readable')",
            str(own_fd),str(other_fd)],pass_fds=(own_fd,other_fd),check=True)
    finally:
        os.close(own_fd);os.close(other_fd)
    token=lambda name:(tmp_path/name/'secret/matrix-token').read_text().strip()
    assert host.register('child','birth')=={'inside':'@zaum-child-child:child.test'}
    async def run():
        async with httpx.AsyncClient() as http:
            d=Dialogue(http,origin,os.environ['ZAUM_CHILD_AS_TOKEN'],Settings(timeout_s=10,page_size=10,poll_interval_s=.1,max_wait_s=2,pairs={}),StaticRegistry({}))
            provider=MatrixBirth(d)
            async def errors(response):
                if response.status_code >= 400 and '/state/' in response.request.url.path:
                    await response.aread()
                    print('Disposable state error:',response.text)
            http.event_hooks['response']=[errors]
            child,parent,indexer=('@zaum-child-'+s+':child.test' for s in ('child','parent','indexer'))
            outside,sender='@zaum-outside-child:child.test','@zaum-pair:child.test'
            await provider.account(outside)
            pair=await provider.room(outside,'zaum-pair-child','child.test',[child,indexer])
            room=await provider.room(sender,'zaum-parent-child','child.test',[child,parent,indexer])
            async def own(name,method,path,body=None):
                response=await http.request(method,origin+'/_matrix/client/v3'+path,
                    headers={'Authorization':'Bearer '+token(name)},json=body)
                assert response.status_code==200,response.text
                return response.json()
            # The child joins first and claims the room; the creator hands over and leaves at once.
            for target in (pair,room):
                await own('child','POST','/join/'+quote(target,safe=''),{})
            await provider.handoff(sender,room,[child,parent])
            for name,rooms in (('parent',(room,)),('indexer',(pair,room))):
                for target in rooms:
                    await own(name,'POST','/join/'+quote(target,safe=''),{})
            members=await own('child','GET','/rooms/'+quote(room,safe='')+'/joined_members')
            assert set(members['joined'])=={child,parent,indexer}
            await own('child','PUT','/rooms/'+quote(room,safe='')+'/send/m.room.message/one',{'msgtype':'m.text','body':'Explicit child send'})
            for user in (child,'@zaum-inside-e2e_birth:child.test'):
                response=await http.get(origin+'/_matrix/client/v3/account/whoami',params={'user_id':user},headers={'Authorization':'Bearer '+d.token})
                # Tuwunel answers 400 M_EXCLUSIVE and Synapse 403 M_FORBIDDEN; both refuse the masquerade.
                assert (response.status_code,response.json()['errcode']) in ((400,'M_EXCLUSIVE'),(403,'M_FORBIDDEN'))
            _,joined=await provider.request(outside,'GET','/joined_rooms')
            assert joined['joined_rooms']==[pair]
    asyncio.run(run())
