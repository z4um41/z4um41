"""Verify real credentials; caller-supplied identity headers carry no authority."""
from dataclasses import dataclass
import ipaddress
import math
import secrets
from urllib.parse import urlsplit

import httpx

from .problems import Failure


@dataclass(frozen=True)
class Principal:
    kind: str
    subject: str
    being: str | None = None
    issuer: str | None = None


class Authentication:
    def __init__(self, *, matrix_http, tailscale_http=None, homeserver, insides,
                 owner_login, owner_nodes=(), hs_token, timeout_s, outside=None,
                 allow_insecure_local_homeserver: bool = False,
                 owner_auth_mode: str = 'tailscale',
                 owner_token: str | None = None,
                 session_verifier=None):
        parsed = urlsplit(homeserver)
        valid_scheme = parsed.scheme == 'https' or (
            allow_insecure_local_homeserver and parsed.scheme == 'http' and bool(parsed.netloc)
        )
        if not valid_scheme or insides is None or not owner_login or not hs_token or not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError('explicit authentication settings required')
        if owner_auth_mode not in ('tailscale', 'bearer_token'):
            raise ValueError('owner_auth_mode must be tailscale or bearer_token')
        if owner_auth_mode == 'tailscale' and (tailscale_http is None or not owner_nodes):
            raise ValueError('tailscale owner authentication requires tailscale_http and owner_nodes')
        if owner_auth_mode == 'bearer_token' and (not owner_token or not owner_token.isascii()):
            raise ValueError('bearer_token owner authentication requires an ASCII owner_token')
        self.outside = outside
        self.matrix, self.tail = matrix_http, tailscale_http
        self.homeserver, self.insides = homeserver.rstrip('/'), insides
        self.owner_login, self.owner_nodes = owner_login, set(owner_nodes)
        self.hs_token, self.timeout = hs_token, timeout_s
        self.owner_auth_mode, self.owner_token = owner_auth_mode, owner_token
        self.session_verifier = session_verifier

    async def authenticate(self, request):
        headers = request.headers.getlist('authorization')
        if len(headers) > 1:
            raise Failure(401, 'credentials', 'Multiple Authorization headers', cause='malformed')
        if headers:
            parts = headers[0].split(' ')
            if len(parts) != 2 or not parts[1] or not parts[1].isascii():
                raise Failure(401, 'credentials', 'One supported authorization credential is required', cause='unknown_token')
            token = parts[1]
            if parts[0].lower() == 'spiffe':
                if self.outside is None:
                    raise Failure(503, 'outside-verifier', 'Outside verifier is not configured')
                return await self.outside.authenticate(token)
            if parts[0].lower() != 'bearer':
                raise Failure(401, 'credentials', 'Unsupported authorization scheme', cause='unknown_token')
            if secrets.compare_digest(token, self.hs_token):
                return Principal('homeserver', self.homeserver)
            if self.owner_auth_mode == 'bearer_token' and secrets.compare_digest(token, self.owner_token):
                return Principal('owner', self.owner_login)
            result = await self._get(self.matrix, self.homeserver + '/_matrix/client/v3/account/whoami',
                                     headers={'Authorization': 'Bearer ' + token})
            if result.status_code in (401, 403):
                raise Failure(401, 'matrix-token', 'The homeserver refused the Matrix token', cause='unknown_token')
            data = self._data(result, 'homeserver')
            user = data.get('user_id')
            insides = await self.insides.identities()
            if not isinstance(user, str) or user not in insides or data.get('is_guest') is True:
                raise Failure(403, 'inside-registration', 'Matrix user is not a registered inside', cause='no_grant')
            return Principal('inside', user, insides[user])
        if self.session_verifier is not None and request.cookies:
            email = self.session_verifier(request.cookies)
            if email:
                return Principal('owner', email)
        if self.owner_auth_mode != 'tailscale':
            raise Failure(401, 'credentials', 'Authorization credential is required', cause='unknown_token')
        # Owner: direct socket peer only. Uvicorn proxy headers MUST be disabled.
        if request.client is None:
            raise Failure(401, 'owner-identity', 'No socket peer', cause='unknown_token')
        address = ipaddress.ip_address(request.client.host)
        if address not in ipaddress.ip_network('100.64.0.0/10') and address not in ipaddress.ip_network('fd7a:115c:a1e0::/48'):
            raise Failure(401, 'credentials', 'No Matrix token or tailnet peer identity', cause='unknown_token')
        peer = f'[{address}]:{request.client.port}' if address.version == 6 else f'{address}:{request.client.port}'
        result = await self._get(self.tail, 'http://local-tailscaled.sock/localapi/v0/whois', params={'addr': peer})
        if result.status_code == 404:
            raise Failure(401, 'owner-identity', 'Tailnet peer is unknown', cause='unknown_token')
        data = self._data(result, 'tailscaled')
        node, user = data.get('Node', {}), data.get('UserProfile', {})
        if (not isinstance(node, dict) or not isinstance(user, dict)
                or node.get('StableID') not in self.owner_nodes or user.get('LoginName') != self.owner_login
                or node.get('Tags')):
            raise Failure(403, 'owner-identity', 'Tailnet peer is not an approved owner device', cause='no_grant')
        return Principal('owner', self.owner_login)

    async def _get(self, client, url, **kwargs):
        try:
            return await client.get(url, timeout=self.timeout, follow_redirects=False, **kwargs)
        except httpx.TransportError:
            raise Failure(503, 'identity-unavailable', 'Identity verifier is unreachable') from None

    @staticmethod
    def _data(result, name):
        if result.status_code != 200:
            raise Failure(503, 'identity-unavailable', name + ' identity verification failed')
        try:
            data = result.json()
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except ValueError:
            raise Failure(503, 'identity-response', name + ' returned an invalid identity response') from None
