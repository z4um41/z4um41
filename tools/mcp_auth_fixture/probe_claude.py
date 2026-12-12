"""Synthetic loopback OAuth/PKCE smoke test of the pinned upstream demo.

Uses disposable CLI configuration and synthetic keychain storage; no real login or model calls.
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
if sys.platform != 'darwin':
    raise RuntimeError('Claude credential isolation was inspected only on macOS')
if subprocess.check_output([shutil.which('claude'),'--version'],text=True).strip() != '2.1.323 (Claude Code)':
    raise RuntimeError('Reinspect storage isolation before testing another Claude version')
processes=[]
terminal_fds=[]
keychain_owned=False
cli_env=None
keychain_service=None
def keychain_attributes(service, account=None):
    # Without -w/-g, security returns item attributes, never the secret.
    args=['security','find-generic-password','-s',service]
    if account is not None: args.extend(['-a',account])
    result=subprocess.run(args,capture_output=True,timeout=10)
    if result.returncode==44: return None
    if result.returncode!=0:
        raise RuntimeError('Cannot inspect keychain attributes; isolation not observed')
    return (result.stdout,result.stderr)

default_before=None
default_observed=False
synthetic_observed=False
outcome=None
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
            import selectors
            import re
            claude_dir=(Path(directory)/'claude-config').resolve(); claude_dir.mkdir(mode=0o700)
            cli_env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','USER','LANG','TMPDIR')}
            cli_env.update(CLAUDE_CONFIG_DIR=str(claude_dir), CLAUDE_SECURESTORAGE_CONFIG_DIR=str(claude_dir),
                           DISABLE_TELEMETRY='1',DISABLE_ERROR_REPORTING='1',NO_COLOR='1')
            keychain_service='Claude Code-credentials-'+hashlib.sha256(str(claude_dir).encode()).hexdigest()[:8]
            existing=subprocess.run(['security','find-generic-password','-a',cli_env['USER'],'-s',keychain_service],capture_output=True)
            assert existing.returncode==44, 'synthetic keychain namespace is not absent'
            default_before=keychain_attributes('Claude Code-credentials')
            default_observed=True
            keychain_owned=True
            executable=shutil.which('claude')
            added=subprocess.run([executable,'mcp','add','--scope','user','--transport','http','zaum_synthetic',resource],
                cwd=directory,env=cli_env,capture_output=True,text=True,timeout=20)
            assert added.returncode==0,added.stderr[-400:]
            import pty,termios
            master,slave=pty.openpty();terminal_fds.extend([master,slave])
            attributes=termios.tcgetattr(slave);attributes[3] &= ~termios.ECHO;termios.tcsetattr(slave,termios.TCSANOW,attributes)
            cli=subprocess.Popen([executable,'mcp','login','zaum_synthetic','--no-browser'],cwd=directory,env=cli_env,
                stdin=slave,stdout=slave,stderr=slave)
            processes.append(cli)
            selector=selectors.DefaultSelector();selector.register(master,selectors.EVENT_READ)
            deadline=time.monotonic()+25
            auth_url=None;captured=''
            while time.monotonic()<deadline:
                if cli.poll() is not None: raise RuntimeError('Claude login exited before authorization URL: '+captured[-1500:])
                if selector.select(timeout=.2):
                    captured += os.read(master,65536).decode()
                    visible=re.sub(r'\x1b\][^\x07]*?(?:\x07|\x1b\\)', '', captured)
                    visible=re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', visible)
                    match=re.search(r'http://localhost:[0-9]+/authorize[^\s]*[\r\n]',visible)
                    if match: auth_url=match.group().strip();break
            selector.close()
            if auth_url is None: raise RuntimeError('Claude did not produce authorization URL within deadline')
            query=parse_qs(urlparse(auth_url).query)
            assert query['code_challenge_method']==['S256']
            duplicates={k:len(v) for k,v in query.items() if len(v)>1}
            assert not duplicates, duplicates
            assert query['resource']==[resource]
            auth=client.get(auth_url)
            assert auth.status_code in (302,303,307)
            login_url=auth.headers['location']; assert login_url.startswith(issuer+'/login?')
            login_state=parse_qs(urlparse(login_url).query)['state'][0]
            callback=client.post(issuer+'/login/callback',data={
                'username':'demo_user','password':'demo_password','state':login_state})
            assert callback.status_code in (302,303,307)
            os.write(master,(callback.headers['location']+'\n').encode())
            selector=selectors.DefaultSelector();selector.register(master,selectors.EVENT_READ)
            deadline=time.monotonic()+25
            while cli.poll() is None and time.monotonic()<deadline:
                if selector.select(timeout=.2): captured += os.read(master,65536).decode()
            selector.close()
            if cli.poll() is None: raise RuntimeError('Claude login callback timed out')
            if cli.returncode!=0: raise RuntimeError('Claude synthetic login failed: '+captured[-600:])
            synthetic_observed=keychain_attributes(keychain_service,cli_env['USER']) is not None
            if not synthetic_observed:
                raise RuntimeError('Synthetic credential item missing; isolation not observed')
            health=subprocess.run([executable,'mcp','get','zaum_synthetic'],cwd=directory,env=cli_env,
                capture_output=True,text=True,timeout=20)
            assert health.returncode==0 and 'Connected' in health.stdout,health.stdout[-500:]+health.stderr[-200:]
            logged_out=subprocess.run([executable,'mcp','logout','zaum_synthetic'],cwd=directory,env=cli_env,
                capture_output=True,text=True,timeout=20)
            assert logged_out.returncode==0
            after=subprocess.run([executable,'mcp','get','zaum_synthetic'],cwd=directory,env=cli_env,
                capture_output=True,text=True,timeout=20)
            assert 'Needs authentication' in after.stdout,after.stdout[-500:]+after.stderr[-200:]
            outcome={'sdk':'2.3.0','claude':'2.1.323','claude_pkce_s256':True,
                'claude_resource_parameter':True,'claude_login':True,'claude_authenticated_health':True,
                'claude_local_logout':True,'credentials_isolated':True,'model_calls':0,'revocation_verified':False}

    finally:
        try:
            for process in processes:
                if process.poll() is None: process.terminate()
            for process in processes:
                try: process.wait(timeout=5)
                except subprocess.TimeoutExpired: process.kill();process.wait(timeout=5)
            for handle in handles: handle.close()
            for fd in terminal_fds: os.close(fd)
            if keychain_owned:
                result=subprocess.run(['security','delete-generic-password','-a',cli_env['USER'],'-s',keychain_service],capture_output=True)
                if result.returncode not in (0,44): raise RuntimeError('synthetic keychain cleanup failed')

        finally:
            if default_observed:
                try:
                    default_unchanged=keychain_attributes('Claude Code-credentials')==default_before
                except Exception:
                    print(json.dumps({'credentials_isolated':False,'error':'isolation not observed'}))
                    raise
                if not synthetic_observed or not default_unchanged:
                    print(json.dumps({'credentials_isolated':False,'error':'isolation not observed',
                        'synthetic_item_observed':synthetic_observed,'default_item_unchanged':default_unchanged}))
                    raise RuntimeError('Credential isolation not observed; inspect keychain attributes before another run')
    if outcome is not None:
        outcome.update(synthetic_item_observed=True,default_item_unchanged=True)
        print(json.dumps(outcome))
