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
            print(json.dumps({'sdk':'2.3.0','expected_upstream_commit':'2118f14f8a19bc158d8a1cf90af58d85d187f849',
                'discovery':True,'unauthenticated_refused':True,'bad_pkce_refused':True,
                'authenticated_initialize':True,'wrong_audience_refused':True,'hostile_origin_refused':True,'hostile_host_refused':True,
                'negotiated_protocol':payload['result']['protocolVersion'],
                'revocation_endpoint_advertised':'revocation_endpoint' in metadata,
                'real_identity_used':False,'cli_compatibility_tested':False}))
    finally:
        for process in processes:
            if process.poll() is None: process.terminate()
        for process in processes:
            try: process.wait(timeout=5)
            except subprocess.TimeoutExpired: process.kill();process.wait(timeout=5)
        for handle in handles: handle.close()
