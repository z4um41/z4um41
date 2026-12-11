"""Synthetic loopback OAuth/PKCE smoke test of the pinned upstream demo.

No Zaum/CLI configuration, real identity, model calls or persistent token store.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time
from urllib.parse import parse_qs, urlparse
import httpx2 as httpx

import sys
import shutil
from importlib.metadata import version

if not __debug__:
    raise RuntimeError('Run fixture probes without Python optimization; assertions verify outcomes')
if version('mcp') != '2.3.0':
    raise RuntimeError('This fixture requires the pinned MCP SDK 2.3.0')
BIN = Path(sys.executable).parent
def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); return sock.getsockname()[1]
a_port, r_port = free_port(), free_port()
assert a_port != r_port
issuer=f'http://localhost:{a_port}'
resource=f'http://localhost:{r_port}/mcp'
env={k:v for k,v in os.environ.items() if not k.startswith('MCP_')}
if subprocess.check_output([shutil.which('codex'),'--version'],text=True).strip() != 'codex-cli 0.167.2':
    raise RuntimeError('Reinspect isolation behavior before testing another Codex version')
processes=[]
with tempfile.TemporaryDirectory(prefix='zaum-oauth-probe-') as directory:
    handles=[]
    try:
        for name,args in [('as',['mcp-simple-auth-as','--port',str(a_port)]),
                          ('rs',['mcp-simple-auth-rs','--port',str(r_port),'--auth-server',issuer,'--oauth-strict'])]:
            log=open(Path(directory)/(name+'.log'),'w');handles.append(log)
            processes.append(subprocess.Popen([str(BIN/args[0]),*args[1:]],stdout=log,stderr=log,env=env))
        with httpx.Client(timeout=5,trust_env=False,follow_redirects=False) as client:
            for url in [issuer+'/.well-known/oauth-authorization-server',f'http://localhost:{r_port}/.well-known/oauth-protected-resource/mcp']:
                deadline=time.monotonic()+15
                while True:
                    if any(p.poll() is not None for p in processes): raise RuntimeError('fixture server exited')
                    try:
                        response=client.get(url)
                        if response.status_code==200: break
                    except httpx.TransportError: pass
                    if time.monotonic()>deadline: raise RuntimeError('fixture startup timeout')
                    time.sleep(.1)
            metadata=client.get(issuer+'/.well-known/oauth-authorization-server').json()
            protected=client.get(f'http://localhost:{r_port}/.well-known/oauth-protected-resource/mcp').json()
            assert protected['resource']==resource
            assert protected['authorization_servers']==[issuer+'/'] or protected['authorization_servers']==[issuer]
            assert metadata['code_challenge_methods_supported']==['S256']
            initialize={'jsonrpc':'2.0','id':1,'method':'initialize','params':{
                'protocolVersion':'2025-11-25','capabilities':{},'clientInfo':{'name':'zaum-synthetic-probe','version':'1'}}}
            headers={'Accept':'application/json, text/event-stream'}
            denied=client.post(resource,json=initialize,headers=headers)
            assert denied.status_code==401
            assert 'resource_metadata=' in denied.headers['www-authenticate']
            registration=client.post(metadata['registration_endpoint'],json={
                'client_name':'Zaum synthetic fixture','redirect_uris':['http://localhost:19999/callback'],
                'token_endpoint_auth_method':'none','grant_types':['authorization_code'],'response_types':['code'],'scope':'user'})
            assert registration.status_code==201, registration.status_code
            cid=registration.json()['client_id']
            def authorize(audience, bad_verifier=False):
                verifier=secrets.token_urlsafe(48)
                challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
                state=secrets.token_urlsafe(24)
                auth=client.get(metadata['authorization_endpoint'],params={
                    'response_type':'code','client_id':cid,'redirect_uri':'http://localhost:19999/callback',
                    'scope':'user','state':state,'resource':audience,'code_challenge':challenge,'code_challenge_method':'S256'})
                assert auth.status_code in (302,303,307),auth.status_code
                login=auth.headers['location']
                assert login.startswith(issuer+'/login?')
                login_state=parse_qs(urlparse(login).query)['state'][0]
                callback=client.post(issuer+'/login/callback',data={
                    'username':'demo_user','password':'demo_password','state':login_state})
                assert callback.status_code in (302,303,307),callback.status_code
                query=parse_qs(urlparse(callback.headers['location']).query)
                assert query['state']==[state]
                result=client.post(metadata['token_endpoint'],data={
                    'grant_type':'authorization_code','client_id':cid,'code':query['code'][0],
                    'redirect_uri':'http://localhost:19999/callback','resource':audience,
                    'code_verifier':'incorrect-verifier' if bad_verifier else verifier})
                if bad_verifier:
                    assert result.status_code==400
                    return None
                assert result.status_code==200,result.status_code
                return result.json()['access_token']
            authorize(resource,bad_verifier=True)
            token=authorize(resource)
            authenticated=client.post(resource,json=initialize,headers={**headers,'Authorization':'Bearer '+token})
            assert authenticated.status_code==200,authenticated.status_code
            hostile_origin=client.post(resource,json=initialize,headers={**headers,
                'Authorization':'Bearer '+token,'Origin':'https://untrusted.example.test'})
            assert hostile_origin.status_code==403,hostile_origin.status_code
            hostile_host=client.post(resource,json=initialize,headers={**headers,
                'Authorization':'Bearer '+token,'Host':'untrusted.example.test'})
            assert hostile_host.status_code==421,hostile_host.status_code
            if authenticated.headers['content-type'].startswith('text/event-stream'):
                payload=json.loads(next(line[6:] for line in authenticated.text.splitlines() if line.startswith('data: ')))
            else: payload=authenticated.json()
            assert 'result' in payload,payload.keys()
            wrong=authorize('http://localhost:19998/unrelated-resource')
            rejected=client.post(resource,json=initialize,headers={**headers,'Authorization':'Bearer '+wrong})
            assert rejected.status_code==401,rejected.status_code
            # The CLI's configuration and file-backed credential store are both disposable.
            import selectors
            import re
            codex_home=Path(directory)/'codex-home'; codex_home.mkdir(mode=0o700)
            (codex_home/'config.toml').write_text(
                'mcp_oauth_credentials_store = "file"\n[mcp_servers.zaum_synthetic]\nurl = '+json.dumps(resource)+'\n')
            cli_env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','USER','LANG','TMPDIR')}
            cli_env['CODEX_HOME']=str(codex_home)
            cli=subprocess.Popen([shutil.which('codex'),'mcp','login','zaum_synthetic','--no-browser',
                '--scopes','user','--oauth-client-registration','dcr'],cwd=directory,env=cli_env,
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1)
            processes.append(cli)
            selector=selectors.DefaultSelector();selector.register(cli.stdout,selectors.EVENT_READ)
            deadline=time.monotonic()+25
            auth_url=None
            captured=""
            while time.monotonic()<deadline:
                if cli.poll() is not None: raise RuntimeError('Codex login exited before authorization URL')
                if selector.select(timeout=.2):
                    captured += os.read(cli.stdout.fileno(),65536).decode()
                    match=re.search(r'http://localhost:[0-9]+/authorize[^\s]*[\r\n]',captured)
                    if match: auth_url=match.group().strip();break
            selector.close()
            if auth_url is None: raise RuntimeError('Codex did not produce authorization URL within deadline')
            query=parse_qs(urlparse(auth_url).query)
            assert query['code_challenge_method']==['S256']
            assert query['resource']==[resource]
            auth=client.get(auth_url)
            assert auth.status_code in (302,303,307)
            login_url=auth.headers['location']; assert login_url.startswith(issuer+'/login?')
            login_state=parse_qs(urlparse(login_url).query)['state'][0]
            callback=client.post(issuer+'/login/callback',data={
                'username':'demo_user','password':'demo_password','state':login_state})
            assert callback.status_code in (302,303,307)
            callback_url=callback.headers['location']
            # --no-browser consumes the callback URL on stdin; no browser/account is involved.
            output,_=cli.communicate(callback_url+'\n',timeout=25)
            if cli.returncode!=0: raise RuntimeError('Codex synthetic login failed: '+output[-600:])
            files=[f for f in codex_home.rglob('*') if f.is_file()]
            credentials=[f for f in files if 'credential' in f.name]
            assert credentials, [f.name for f in files]
            def access_tokens(value):
                if isinstance(value,dict):
                    return [v for k,v in value.items() if k=='access_token' and isinstance(v,str)] + [
                        token for k,v in value.items() if k!='access_token' for token in access_tokens(v)]
                if isinstance(value,list): return [token for v in value for token in access_tokens(v)]
                return []
            saved=[token for f in credentials for token in access_tokens(json.loads(f.read_text()))]
            assert len(saved)==1
            cli_initialized=client.post(resource,json=initialize,headers={**headers,'Authorization':'Bearer '+saved[0]})
            assert cli_initialized.status_code==200,cli_initialized.status_code
            logged_out=subprocess.run([shutil.which('codex'),'mcp','logout','zaum_synthetic'],
                cwd=directory,env=cli_env,capture_output=True,text=True,timeout=15)
            assert logged_out.returncode==0
            remaining=[token for f in credentials if f.exists() for token in access_tokens(json.loads(f.read_text()))]
            assert saved[0] not in remaining
            print(json.dumps({'sdk':'2.3.0','codex':'0.167.2','registration':'dcr',
                'codex_pkce_s256':True,'codex_resource_parameter':True,'codex_login':True,
                'codex_local_logout':True,'codex_saved_token_initializes_mcp':True,'credentials_isolated':True,'model_calls':0,
                'revocation_verified':False,'claude_cli_tested':False}))

    finally:
        for process in processes:
            if process.poll() is None: process.terminate()
        for process in processes:
            try: process.wait(timeout=5)
            except subprocess.TimeoutExpired: process.kill();process.wait(timeout=5)
        for handle in handles: handle.close()
