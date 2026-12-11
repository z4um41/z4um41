"""Synthetic SDK-route revocation and expired-token admission checks.

Uses in-memory ASGI transports and seeded fake tokens, not a production issuer
or a complete login flow. The upstream demo's revocation hook has an old string
signature; this fixture adapter implements the current typed provider contract.
"""
import asyncio
import json
import time
from importlib.metadata import version

import httpx2
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from mcp.server import MCPServer
from mcp.server.auth.provider import AccessToken, RefreshToken, ProviderTokenVerifier
from mcp.server.auth.routes import create_auth_routes
from mcp.server.auth.settings import AuthSettings, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull
from mcp_simple_auth.simple_auth_provider import SimpleAuthSettings, SimpleOAuthProvider

if not __debug__:
    raise RuntimeError('Run without Python optimization; assertions verify outcomes')
if version('mcp') != '2.3.0':
    raise RuntimeError('This fixture requires MCP SDK 2.3.0')

ISSUER = 'http://127.0.0.1:19001'
RESOURCE = 'http://127.0.0.1:19002/mcp'


class FixtureProvider(SimpleOAuthProvider):
    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        # Current SDK passes a verified token object, not its string value.
        self.tokens.pop(token.token, None)


async def main():
    provider = FixtureProvider(SimpleAuthSettings(demo_username='synthetic', demo_password='synthetic',
        mcp_scope='user', _env_file=None), ISSUER+'/login', ISSUER)
    for cid in ('owner', 'other'):
        await provider.register_client(OAuthClientInformationFull(client_id=cid,
            client_name='Synthetic '+cid, redirect_uris=[AnyHttpUrl('http://127.0.0.1:19999/callback')],
            token_endpoint_auth_method='none', grant_types=['authorization_code'], response_types=['code']))
    token = AccessToken(token='synthetic-access', client_id='owner', scopes=['user'],
        resource=RESOURCE, subject='synthetic', expires_at=int(time.time())+3600)
    provider.tokens[token.token] = token
    as_app = Starlette(routes=create_auth_routes(provider, AnyHttpUrl(ISSUER),
        revocation_options=RevocationOptions(enabled=True)))
    server = MCPServer('Synthetic revocation fixture', token_verifier=ProviderTokenVerifier(provider),
        auth=AuthSettings(issuer_url=AnyHttpUrl(ISSUER),resource_server_url=AnyHttpUrl(RESOURCE),
                          required_scopes=['user'],validate_token_resource=True))
    rs_app = server.streamable_http_app()
    message = {'jsonrpc':'2.0','id':1,'method':'initialize','params':{
        'protocolVersion':'2025-11-25','capabilities':{},'clientInfo':{'name':'synthetic-revocation','version':'1'}}}
    headers={'Accept':'application/json, text/event-stream','Authorization':'Bearer '+token.token}
    async with rs_app.router.lifespan_context(rs_app):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=as_app),base_url=ISSUER) as auth, \
                httpx2.AsyncClient(transport=httpx2.ASGITransport(app=rs_app),base_url=RESOURCE) as resource:
            metadata = (await auth.get('/.well-known/oauth-authorization-server')).json()
            assert metadata['revocation_endpoint']==ISSUER+'/revoke'
            initial=await resource.post(RESOURCE,json=message,headers=headers)
            assert initial.status_code==200
            session_id=initial.headers['mcp-session-id']
            # A foreign client gets a non-disclosing response, but cannot revoke the owner's token.
            foreign = await auth.post('/revoke',data={'client_id':'other','client_secret':'','token':token.token})
            assert foreign.status_code==200
            assert (await resource.post(RESOURCE,json=message,headers=headers)).status_code==200
            invalid = await auth.post('/revoke',data={'client_id':'unknown','client_secret':'','token':token.token})
            assert invalid.status_code==401
            revoked = await auth.post('/revoke',data={'client_id':'owner','client_secret':'','token':token.token})
            assert revoked.status_code==200
            assert token.token not in provider.tokens
            resumed_headers={**headers,'Mcp-Session-Id':session_id,'MCP-Protocol-Version':'2025-11-25'}
            resumed=await resource.post(RESOURCE,json={'jsonrpc':'2.0','id':2,'method':'tools/list'},headers=resumed_headers)
            assert resumed.status_code==401  # transport session IDs are not continuing authority
            assert (await resource.post(RESOURCE,json=message,headers=headers)).status_code==401
            again = await auth.post('/revoke',data={'client_id':'owner','client_secret':'','token':token.token})
            assert again.status_code==200
            # Seed an explicitly expired record. This is deterministic expiry admission,
            # not a wall-clock expiry/refresh test of an installed CLI.
            expired=token.model_copy(update={'token':'synthetic-expired','expires_at':int(time.time())-10})
            provider.tokens[expired.token]=expired
            response=await resource.post(RESOURCE,json=message,
                headers={**headers,'Authorization':'Bearer '+expired.token})
            assert response.status_code==401
    print(json.dumps({'sdk':'2.3.0','fixture_typed_revocation_adapter':True,
        'owner_revocation_denies_next_request':True,'existing_session_denied_after_revocation':True,'foreign_client_cannot_revoke':True,
        'unknown_client_refused':True,'repeat_revocation_idempotent':True,
        'expired_record_refused':True,'live_cli_expiry_or_refresh_tested':False,
        'production_issuer_tested':False,'model_calls':0}))


if __name__=='__main__':
    asyncio.run(main())
