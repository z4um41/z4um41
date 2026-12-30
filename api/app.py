"""Additive Zaum API. Existing routes remain live until reviewed Prime evidence."""
from contextlib import asynccontextmanager, nullcontext, suppress
import asyncio
from datetime import datetime
import json
import secrets
from decimal import Decimal
import os
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
import httpx
from fastapi import FastAPI, Request, Response, Depends, Query
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse
from starlette.exceptions import HTTPException

from client.client import AllowanceRefused, RequestUnfit
from apis import refusals
from apis.model import app as models, envelope, allowances
import runtime_config
from .auth import Authentication
from .outside_identity import OutsideAuthentication, Settings as OutsideSettings
from .reads import Reads
from . import dialogue as pair_dialogue
from .beings import Registry, Registration
from . import birth, funding_notice, inside_store, provisioner
from . import status as status_reads
from . import tools as broker
from . import memory as memory_reads, context as context_reads
from .schemas import OutsideIdentity, MemoryTool, MemorySearch, MemoryResult, MemoryToolResult, ContextResult, ContextAccess
from .problems import Problem, Failure, response, event
from . import connectors, gate, custody, owner_ops, qr, soma, sso, ui
from witness.disclosure import export_disclosure
from witness.store import WitnessStore
from witness.verify import VerificationError, verify_bundle
from .schemas import WitnessDisclosure, WitnessRecords
from .schemas import ModelCall, CallResult, QuoteResult, Funding, Envelope, NoticeAmount, Stop, Health, Pointers, Spend


@asynccontextmanager
async def lifespan(app):
    config = json.loads(Path(os.environ['ZAUM_API_CONFIG']).read_text())
    origin = urlsplit(config['origin'])
    if (origin.scheme not in ('http', 'https') or not origin.netloc or origin.path
            or origin.query or origin.fragment or origin.username or origin.password):
        raise ValueError('API origin must be an explicit scheme and authority only')
    if type(config['pool_size']) is not int or config['pool_size'] < 1:
        raise ValueError('positive pool_size required')
    notice_settings = funding_notice.settings(config['funding_notices'])
    app.state.status_settings = status_reads.Settings.model_validate(config['status'])
    app.state.origin = config['origin']
    app.state.provisioner = provisioner.Provisioner(provisioner.Settings.model_validate(config['provisioner']))
    credentials = Path(os.environ['CREDENTIALS_DIRECTORY'])
    owner_auth_mode = config.get('owner_auth_mode', 'tailscale')
    tail_ctx = (httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=config['tailscale_socket']), trust_env=False)
                if owner_auth_mode == 'tailscale' else nullcontext(None))
    async with httpx.AsyncClient(trust_env=False) as http, tail_ctx as tail, asyncpg.create_pool(
                config['models_dsn'], min_size=1, max_size=config['pool_size']) as pool:
        app.state.pool = pool
        app.state.beings = Registry(app.state.pool)
        if 'insides' in config or 'pairs' in config['dialogue']:
            raise ValueError('Import registrations to api.beings and remove insides/dialogue.pairs from config')
        pairs = await app.state.beings.pairs()
        owner_token = (credentials / 'owner-token').read_text().strip() if owner_auth_mode == 'bearer_token' else None
        app.state.sso = sso.OwnerSSO.from_env(origin=config['origin'], fallback_email=config.get('owner_login', ''))
        # Without Google sign-in, a browser signs in by pasting the owner token once.
        app.state.token_signin = (sso.TokenSignIn(owner_login=config['owner_login'], origin=config['origin'])
                                  if app.state.sso is None and owner_auth_mode == 'bearer_token' else None)
        browser_session = app.state.sso or app.state.token_signin
        app.state.auth = Authentication(matrix_http=http, tailscale_http=tail if owner_auth_mode == 'tailscale' else None,
            homeserver=config['homeserver'], insides=app.state.beings, owner_login=config['owner_login'],
            owner_nodes=config.get('owner_nodes', ()), hs_token=(credentials / 'hs-token').read_text().strip(),
            timeout_s=config['identity_timeout_s'],
            allow_insecure_local_homeserver=bool(config.get('allow_insecure_local_homeserver', False)),
            owner_auth_mode=owner_auth_mode, owner_token=owner_token,
            session_verifier=(browser_session.verify_request_cookies if browser_session is not None else None))
        app.state.http = http
        dialogue_settings = pair_dialogue.Settings.model_validate({**config['dialogue'], 'pairs': pairs})
        if any(pair.indexer != runtime_config.installation()['memory']['matrix_id']
               for pair in dialogue_settings.pairs.values()):
            raise ValueError('Pair indexer differs from the installation Matrix identity')
        app.state.dialogue = pair_dialogue.Dialogue(http, config['homeserver'],
            (credentials / 'as-token').read_text().strip(), dialogue_settings, app.state.beings, pool=app.state.pool)
        custody_key_path = credentials / 'custody-key'
        if custody_key_path.is_file():
            app.state.custody = custody.CustodyStore(app.state.pool, custody.load_master_key(credentials), dialogue=app.state.dialogue)
        else:
            app.state.custody = None
        witness_dir = os.environ.get('ZAUM_WITNESS_DIR') or config.get('witness_dir')
        app.state.witness = WitnessStore(witness_dir) if witness_dir else None
        app.state.owner_ops = owner_ops.OwnerOps(app.state.pool, witness=app.state.witness, custody=app.state.custody)
        # 'daemon': this API only reads the witness store, and the witness daemon commits observations.
        # 'api': observations are committed here as they arrive.
        witness_writer = os.environ.get('ZAUM_WITNESS_WRITER') or config.get('witness_writer', 'api')
        if witness_writer not in ('api', 'daemon'):
            raise ValueError("witness_writer must be 'api' or 'daemon'")
        app.state.soma = soma.SomaStore(app.state.pool,
            witness=app.state.witness if witness_writer == 'api' else None)
        app.state.provider_keys = models.read_provider_keys()
        settings = runtime_config.installation()['model_api']
        app.state.provider_timeout_s = float(settings['provider_timeout_s'])
        app.state.fit_profiles = models.fit.load(settings['fit_profiles'])
        outside_cfg = dict(config['outside_identity'])
        if outside_cfg.get('verifier') == 'local_jwt' and 'public_key_pem' not in outside_cfg:
            outside_cfg['public_key_pem'] = (credentials / 'outside-jwt.pub').read_text()
        app.state.auth.outside = OutsideAuthentication(OutsideSettings.model_validate(outside_cfg), app.state.pool, http=http)
        app.state.reads = Reads(config["models_dsn"], app.state.pool, config["pool_size"])
        notice_task = asyncio.create_task(funding_notice.run(config['models_dsn'], notice_settings))
        try:
            yield
        finally:
            notice_task.cancel()
            with suppress(asyncio.CancelledError):
                await notice_task
            await app.state.reads.close()


def principal(request: Request):
    return request.state.principal


def require(request, *kinds):
    person = principal(request)
    if person.kind not in kinds:
        raise Failure(403, 'caller', 'This resource does not admit this caller', cause='no_grant')
    return person


def create_app(*, startup=lifespan):
    app = FastAPI(title='Zaum API', version='1', docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=startup, redirect_slashes=False,
                  responses={str(s): {'model': Problem, 'content': {'application/problem+json': {}},
                                     'description': 'Named failure; no substitute result'}
                             for s in (400, 401, 402, 403, 404, 405, 409, 422, 500, 502, 503)})

    @app.middleware('http')
    async def boundary(request, call_next):
        try:
            origin = app.state.origin
            if request.headers.get('host') != urlsplit(origin).netloc:
                raise Failure(400, 'host', 'Request Host does not match this API')
            public_sso_paths = ('/auth/login', '/auth/callback', '/auth/logout', '/auth/token', '/privacy', '/terms', '/sms-opt-in')
            accept_html = 'text/html' in (request.headers.get('accept') or '').lower()
            sso_enabled = (getattr(app.state, 'sso', None) is not None
                           or getattr(app.state, 'token_signin', None) is not None)
            if request.url.path == '/healthz' or request.url.path in public_sso_paths:
                if (request.url.path in ('/auth/logout', '/auth/token') and request.method not in ('GET', 'HEAD', 'OPTIONS')
                        and request.headers.get('origin') not in (None, origin)):
                    raise Failure(403, 'origin', 'Owner mutation has a foreign browser origin', cause='no_grant')
            elif request.url.path == '/' and request.method == 'GET' and sso_enabled and accept_html:
                # Let owner_console_html render the sign-in page on unauthenticated HTML visits.
                pass
            else:
                request.state.principal = await app.state.auth.authenticate(request)
                if (request.state.principal.kind == 'owner' and request.method not in ('GET', 'HEAD', 'OPTIONS')
                        and request.headers.get('origin') not in (None, origin)):
                    raise Failure(403, 'origin', 'Owner mutation has a foreign browser origin', cause='no_grant')
            return await call_next(request)
        except Failure as error:
            return failed(request, error)
        except Exception as error:
            # Exception messages can contain tokens, SQL or provider content. Keep only type.
            event('internal:' + type(error).__name__, status=500)
            return response(request, Failure(500, 'internal', 'The API failed; inspect its operational record'))

    def failed(request, error):
        if error.cause is not None:
            refusals.record('zaum', error.cause, request)
        person = getattr(request.state, 'principal', None)
        event(error.code, status=error.status, actor=person.subject if person else None, call_id=error.call_id)
        return response(request, error)

    @app.exception_handler(Failure)
    async def named_failure(request, error):
        return failed(request, error)

    @app.exception_handler(AllowanceRefused)
    async def context_funding_failure(request, error):
        return failed(request, Failure(402, 'funding-refused', 'Context model funding was refused'))

    @app.exception_handler(RequestUnfit)
    async def context_fit_failure(request, error):
        attempts = [{'route': a['route'], 'unfit': a['unfit'], 'fit': a.get('fit')}
                    for a in error.body.get('attempts', []) if 'unfit' in a]
        return failed(request, Failure(422, 'model-unfit', 'Context summary does not fit its model', attempts=attempts))

    @app.exception_handler(HTTPException)
    async def http_failure(request, error):
        return failed(request, Failure(error.status_code, 'http', str(error.detail)))

    @app.exception_handler(RequestValidationError)
    async def invalid(request, error):
        # Pydantic's errors include the submitted body. Do not reflect it.
        return failed(request, Failure(422, 'request', 'Request does not match the documented schema'))

    @app.get('/healthz', response_model=Health)
    async def health():
        return Health(status='alive')

    def _legal_page(title: str, body_html: str) -> HTMLResponse:
        html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
  body {{ margin:0; padding:40px 20px; background:#0b0e14; color:#e6edf3;
         font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; line-height:1.6; }}
  main {{ max-width:680px; margin:0 auto; background:#161b22; border:1px solid #30363d;
          border-radius:12px; padding:32px; }}
  h1 {{ font-size:20px; margin:0 0 12px; }}
  h2 {{ font-size:15px; margin:20px 0 8px; color:#58a6ff; }}
  p, li {{ font-size:14px; color:#c9d1d9; }}
  a {{ color:#58a6ff; }}
</style>
</head>
<body><main>{body_html}<p style="margin-top:24px;"><a href="/">Back to Console</a></p></main></body>
</html>"""
        return HTMLResponse(
            html,
            headers={
                'Cache-Control': 'public, max-age=300',
                'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
            },
        )

    @app.get('/privacy', response_class=HTMLResponse)
    async def privacy_page():
        return _legal_page(
            'Privacy Policy',
            '<h1>Privacy Policy</h1>'
            '<p>This installation runs open-source ZAUM software designed so a single human owner retains control over their own data, credentials, and memory.</p>'
            '<h2>What We Collect</h2>'
            '<p>Only the information you explicitly provide or connect (such as your verified email for sign-in, your phone number if you opt in to SMS/voice, and any external connectors you choose to authorize).</p>'
            '<h2>How SMS &amp; Mobile Information Is Used</h2>'
            '<p>If you opt in to SMS or voice messaging, your phone number is used strictly for verification codes, reminders, conversation summaries, and two-way assistance you initiate or authorize.</p>'
            '<p><strong>No mobile information, phone numbers, or SMS opt-in consent data will be sold, rented, or shared with third parties or affiliates for marketing or promotional purposes.</strong></p>'
            '<h2>Security &amp; Verifiability</h2>'
            '<p>External credentials are stored encrypted in custody and released only on audited calls. Witness proofs submitted to public timestamping calendars contain only 32-byte SHA-256 digests — never message contents or personal data.</p>'
            '<h2>Opt-Out &amp; Support</h2>'
            '<p>Reply <strong>STOP</strong> to any SMS message to opt out immediately. Reply <strong>HELP</strong> for assistance.</p>'
        )

    @app.get('/sms-opt-in', response_class=HTMLResponse)
    async def sms_opt_in_page():
        return _legal_page(
            'SMS Opt-In & Messaging Instructions',
            '<h1>SMS Opt-In &amp; Messaging Instructions</h1>'
            '<p>People opt in to receive SMS messages from this ZAUM personal AI installation in two explicit ways:</p>'
            '<h2>1. Authenticated Console Opt-In</h2>'
            '<p>During setup or in settings after signing in to the console, the owner may enter their mobile number and check an explicit opt-in consent box stating: '
            '<em>&ldquo;I agree to receive SMS messages from ZAUM (verification codes, reminders, summaries, and two-way assistant replies). Message frequency varies. Msg &amp; data rates may apply. Reply STOP to opt out or HELP for help.&rdquo;</em></p>'
            '<h2>2. Inbound SMS / Call Initiation</h2>'
            '<p>A user may initiate messaging directly by texting or calling the installation\'s phone number. Only transactional verification codes, requested reminders, voice summaries, and conversational replies are sent.</p>'
            '<h2>Opt-Out &amp; Support</h2>'
            '<ul>'
            '<li>Reply <strong>STOP</strong> at any time to opt out immediately.</li>'
            '<li>Reply <strong>HELP</strong> at any time for help.</li>'
            '<li>Message frequency varies. Message and data rates may apply.</li>'
            '</ul>'
            '<p><a href="/privacy">Privacy Policy</a> &middot; <a href="/terms">Terms of Service</a></p>'
        )

    @app.get('/terms', response_class=HTMLResponse)
    async def terms_page():
        return _legal_page(
            'Terms of Service',
            '<h1>Terms of Service</h1>'
            '<p>This service provides access to an open-source (0BSD) ZAUM personal AI installation. Hosted instances offered during early access are provided free of charge at the operator\'s expense and may carry usage or spend limits.</p>'
            '<h2>SMS &amp; Voice Messaging Program</h2>'
            '<ul>'
            '<li><strong>Program:</strong> Transactional and conversational assistant messages including one-time verification codes, reminders, conversation summaries, and requested two-way replies.</li>'
            '<li><strong>Opt-in:</strong> You opt in by verifying your phone number in the console or by texting/calling the installation\'s phone number directly.</li>'
            '<li><strong>Opt-out:</strong> Reply <strong>STOP</strong> at any time to stop receiving SMS messages.</li>'
            '<li><strong>Help:</strong> Reply <strong>HELP</strong> at any time for support.</li>'
            '<li><strong>Frequency &amp; rates:</strong> Message frequency varies. Message and data rates may apply. Carriers are not liable for delayed or undelivered messages.</li>'
            '</ul>'
            '<h2>No Warranty</h2>'
            '<p>The software and any hosted instance are provided "as is", without warranty of any kind, express or implied, consistent with the 0BSD license.</p>'
        )

    @app.get('/openapi.json', response_model=dict, dependencies=[Depends(principal)])
    async def schema():
        return app.openapi()

    @app.post('/v1/beings', response_model=dict)
    async def birth_being(body: birth.Birth, request: Request):
        person = require(request, 'owner', 'inside')
        result = await birth.create(request, person, body)
        event('being-born', status=200, actor=person.subject)
        return result

    @app.get('/v1/beings/{being}/birth', response_model=dict)
    async def birth_record(being: str, request: Request):
        person = require(request, 'owner', 'inside')
        return await birth.inspect(request, person, being)

    @app.get('/v1/beings', response_model=list[Registration])
    async def beings(request: Request):
        return await app.state.beings.visible(principal(request))

    @app.get('/v1/identity', response_model=OutsideIdentity, dependencies=[Depends(principal)])
    async def outside_identity(request: Request):
        """Return the verified outside registration; no caller-supplied identity fields."""
        person = require(request, 'outside')
        event('outside-authenticated', status=200, actor=person.subject)
        return {'kind': person.kind, 'issuer': person.issuer, 'subject': person.subject, 'being': person.being}

    @app.get('/v1/dialogue', response_model=pair_dialogue.Configuration)
    async def dialogue_configuration(request: Request):
        person = require(request, 'inside', 'outside')
        pair = await app.state.beings.pair(person.being)
        await app.state.dialogue.check(pair)
        return pair_dialogue.configuration(pair)

    @app.post('/v1/dialogue', response_model=pair_dialogue.Receipt)
    async def dialogue_send(body: pair_dialogue.Send, request: Request):
        person = require(request, 'outside')
        result = await app.state.dialogue.send(person.being, body)
        event('dialogue-sent', status=200, actor=person.subject)
        return result

    @app.get('/v1/dialogue/events', response_model=pair_dialogue.Events)
    async def dialogue_events(request: Request, wait_s: float = Query(ge=0), after: str | None = None):
        """Ordered long-poll stream. Resume after next_event_id; omit after to read from the start."""
        person = require(request, 'outside')
        if set(request.query_params) - {'wait_s', 'after'}:
            raise Failure(422, 'dialogue-query', 'Only wait_s and after are accepted')
        async def refresh():
            current = await app.state.auth.authenticate(request)
            if current != person:
                raise Failure(403, 'dialogue-identity', 'Outside registration changed during the read', cause='no_grant')
        result = await app.state.dialogue.events(person.being, after, wait_s, refresh)
        event('dialogue-read', status=200, actor=person.subject)
        from fastapi.responses import JSONResponse
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})

    @app.get('/docs', response_class=HTMLResponse, dependencies=[Depends(principal)])
    async def docs():
        return get_swagger_ui_html(openapi_url='/openapi.json', title='Zaum API')

    async def call_model(request, body, execute):
        person = require(request, 'inside', 'outside')
        result = await execute(request, person.being, person.kind, body.model_dump(exclude_none=True),
                               allow_fallbacks=False)
        value = json.loads(result.body)
        if result.status_code >= 400:
            routes = [a['route'] for a in value.get('attempts', value.get('quotes', []))]
            detail = f"Model {body.kind} failed for {person.being}"
            if routes:
                detail += ': ' + ', '.join(routes)
            if 'call_id' in value:
                detail += f"; call {value['call_id']}"
            if result.status_code in (402, 409):
                detail += '; ' + value['error']
            # Detailed provider/fit/funding evidence stays in the existing call ledger.
            code = 'model-call'
            attempts = None
            if result.status_code == 422 and value.get('unfit') is True:
                code = 'model-unfit'
                attempts = [{'route': a['route'], 'unfit': a['unfit'], 'fit': a['fit']}
                            for a in value['attempts'] if 'unfit' in a]
            elif result.status_code == 402:
                code = 'funding-refused'
            raise Failure(result.status_code, code, detail, call_id=value.get('call_id'), attempts=attempts)
        if execute is models.execute_chat:
            event('model-call-completed', status=200, actor=person.subject,
                  call_id=value['call_id'], work_ref=body.work_ref)
        return value

    @app.post('/v1/tools/{tool}/calls', response_model=MemoryToolResult, dependencies=[Depends(principal)])
    async def tool_call(tool: str, body: MemoryTool, request: Request):
        """Broker search_memory under the inside's current grant and embedding ledger.

        Other tool names are refused; local dialogue/being tools are not migrated here.
        """
        return await broker.call(request, require(request, 'inside'), tool, body)

    @app.post('/v1/memory/search', response_model=MemoryResult, dependencies=[Depends(principal)])
    async def search_memory(body: MemorySearch, request: Request):
        person = require(request, 'inside')
        memory = await app.state.reads.memory(request)
        try:
            return await memory_reads.search(memory, person,
                body.model_dump(exclude={'work_ref'}, exclude_unset=True), body.work_ref)
        finally:
            await memory.close()

    @app.get('/v1/context', response_model=ContextResult | ContextAccess, dependencies=[Depends(principal)])
    async def context(request: Request, work_id: int | None = Query(default=None, gt=0),
                      source_key: list[str] = Query(default=[]), room_id: str | None = None,
                      previous_engagement: datetime | None = None, session_id: int | None = Query(default=None, gt=0)):
        """Context from assigned work, or current authority for one room during history/replay reads."""
        person = require(request, 'inside')
        if set(request.query_params) - {'work_id', 'source_key', 'room_id', 'previous_engagement', 'session_id'}:
            raise Failure(422, 'context-request', 'Unknown context query parameter')
        if (room_id is None) == (work_id is None):
            raise Failure(422, 'context-request', 'Specify either work_id or room_id')
        if previous_engagement is not None and previous_engagement.tzinfo is None:
            raise Failure(422, 'context-time', 'previous_engagement requires a UTC offset')
        memory = await app.state.reads.memory(request)
        try:
            if room_id is not None:
                if source_key or session_id is not None or previous_engagement is not None:
                    raise Failure(422, 'context-request', 'Room authority reads accept room_id only')
                return await memory_reads.access(memory, person, room_id)
            cfg, pool, tenant, settings = await app.state.reads.context_resources(person)
            if cfg['dialogue']['transport'] == 'matrix':
                cfg['dialogue'] = pair_dialogue.configuration(await app.state.beings.pair(person.being))
            return await context_reads.assemble(request, person, cfg, pool,
                memory, work_id, source_key,
                previous_engagement.isoformat() if previous_engagement else None, session_id, tenant=tenant, settings=settings)
        finally:
            await memory.close()

    @app.post('/v1/model-calls', response_model=CallResult | gate.WakeResult, dependencies=[Depends(principal)])
    async def model_call(body: ModelCall | gate.WakeCall, request: Request):
        """Inside Matrix token or outside SVID; kind and work attribution required. No model fallback."""
        if isinstance(body, gate.WakeCall):
            return await gate.execute(request, require(request, "inside"), body)
        return await call_model(request, body, models.execute_chat)

    @app.post('/v1/model-calls/quote', response_model=QuoteResult, dependencies=[Depends(principal)])
    async def model_quote(body: ModelCall, request: Request):
        """Inside Matrix token; informational quote, not a reservation."""
        return await call_model(request, body, models.execute_quote)

    @app.get('/v1/model-calls/pointers', response_model=Pointers, dependencies=[Depends(principal)])
    async def pointers(request: Request):
        """Caller's effective chat/summary routes; legacy fallback rows are not effective here."""
        person = require(request, 'inside', 'outside')
        async with app.state.pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM models.current_pointers WHERE being=$1", person.being)
        views, analyses = {}, {}
        for row in rows:
            view = models._pointer(row)
            if row['side'] == person.kind and row['kind'] in ('chat', 'summary'):
                view['fallbacks'] = []
            if row['kind'] == 'chat':
                views[row['side']] = view
            else:
                analyses.setdefault(row['side'], {})[row['kind']] = view
        if person.kind not in views or 'summary' not in analyses.get(person.kind, {}):
            raise Failure(409, 'model-pointer', 'Caller chat and summary pointers must both be configured')
        return {'being': person.being, 'pointers': views, 'analyses': analyses,
                'how_to_change': 'Model settings change through the owner; chat and summary attempt only the selected route.'}

    async def owner_status(request):
        require(request, 'owner')
        return await status_reads.read(app.state.reads, app.state.pool,
                                       (await app.state.beings.identities()).values(), app.state.status_settings)

    @app.get('/v1/status', response_model=status_reads.Status, dependencies=[Depends(principal)])
    async def status(request: Request):
        result = await owner_status(request)
        from fastapi.responses import JSONResponse
        return JSONResponse(jsonable_encoder(result), headers={'Cache-Control': 'no-store'})

    @app.get('/status', response_class=HTMLResponse, dependencies=[Depends(principal)])
    async def status_page(request: Request):
        return HTMLResponse(status_reads.page(await owner_status(request)), headers={
            'Cache-Control': 'no-store', 'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'",
            'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer'})

    @app.get('/v1/console', response_model=dict, dependencies=[Depends(principal)])
    async def owner_console_json(request: Request):
        require(request, 'owner')
        snap = await ui.console_snapshot(
            app.state.pool,
            custody_store=getattr(app.state, 'custody', None),
            witness_store=getattr(app.state, 'witness', None),
        )
        from fastapi.responses import JSONResponse
        return JSONResponse(snap, headers={'Cache-Control': 'no-store'})

    @app.get('/v1/console/traces', response_model=dict, dependencies=[Depends(principal)])
    async def owner_console_traces(request: Request, limit: int = 25):
        require(request, 'owner')
        data = ui.load_face_traces(limit=max(1, min(limit, 100)))
        from fastapi.responses import JSONResponse
        return JSONResponse(data, headers={'Cache-Control': 'no-store'})

    @app.post('/v1/console/chat', response_model=dict, dependencies=[Depends(principal)])
    async def owner_console_chat(request: Request):
        require(request, 'owner')
        body = await request.json()
        message = str(body.get('message') or '').strip()
        if not message:
            raise Failure(400, 'console-chat', 'message is required')
        face_internal = os.environ.get('ZAUM_FACE_INTERNAL_URL', 'http://face-outside:8090').rstrip('/')
        fwd_headers: dict[str, str] = {}
        if request.headers.get('authorization'):
            fwd_headers['Authorization'] = request.headers['authorization']
        if request.headers.get('cookie'):
            fwd_headers['Cookie'] = request.headers['cookie']
        async with httpx.AsyncClient(timeout=60.0) as client_http:
            sess_res = await client_http.post(f'{face_internal}/v1/face/voice-session', headers=fwd_headers, json={})
            sess_res.raise_for_status()
            token = (sess_res.json() or {}).get('token', '')
            chat_res = await client_http.post(
                f'{face_internal}/v1/face/chat/completions',
                headers={'Authorization': f'Bearer {token}'},
                json={'model': 'zaum-outside', 'stream': False, 'messages': [{'role': 'user', 'content': message}]},
            )
            chat_res.raise_for_status()
            choices = (chat_res.json() or {}).get('choices') or []
            reply = ((choices[0].get('message') or {}).get('content') or '') if choices else ''
        from fastapi.responses import JSONResponse
        return JSONResponse({'reply': reply}, headers={'Cache-Control': 'no-store'})

    @app.get('/auth/login', response_class=HTMLResponse)
    async def owner_sso_login():
        provider = getattr(app.state, 'sso', None)
        if provider is None:
            return sso.render_login_html(error='Google Sign-In is not configured on this installation.')
        from starlette.responses import RedirectResponse
        state = provider.new_state()
        resp = RedirectResponse(url=provider.build_login_url(state=state), status_code=302)
        resp.set_cookie(
            sso.STATE_COOKIE,
            state,
            max_age=600,
            httponly=True,
            secure=provider.origin.startswith('https://'),
            samesite='lax',
            path='/',
        )
        return resp

    @app.get('/auth/callback', response_class=HTMLResponse)
    async def owner_sso_callback(request: Request, code: str = '', state: str = ''):
        provider = getattr(app.state, 'sso', None)
        if provider is None:
            return sso.render_login_html(error='Google Sign-In is not configured.')
        expected_state = request.cookies.get(sso.STATE_COOKIE, '')
        if not code or not state or not expected_state or not secrets.compare_digest(state, expected_state):
            return sso.render_login_html(error='Invalid or expired sign-in state. Please try again.')
        try:
            email = await provider.exchange_and_verify(code)
        except Exception as exc:
            return sso.render_login_html(error=f'Sign-in failed: {exc}')
        from starlette.responses import RedirectResponse
        session_jwt = provider.mint_session_cookie(email)
        resp = RedirectResponse(url='/', status_code=302)
        resp.delete_cookie(sso.STATE_COOKIE, path='/')
        resp.set_cookie(
            sso.SESSION_COOKIE,
            session_jwt,
            max_age=sso.SESSION_TTL_S,
            httponly=True,
            secure=provider.origin.startswith('https://'),
            samesite='lax',
            path='/',
        )
        return resp

    @app.post('/auth/token', response_class=HTMLResponse)
    async def owner_token_sign_in(request: Request):
        """Exchange the owner token, pasted into the sign-in page, for a browser session cookie."""
        signin = getattr(app.state, 'token_signin', None)
        if signin is None:
            raise Failure(404, 'token-sign-in', 'Token sign-in is not enabled on this installation')
        from urllib.parse import parse_qs
        raw = await request.body()
        if len(raw) > 4096:
            raise Failure(413, 'token-sign-in', 'Sign-in request is too large')
        try:
            supplied = parse_qs(raw.decode('ascii')).get('token', [''])[0].strip()
        except UnicodeDecodeError:
            supplied = ''
        # compare_digest accepts only ASCII text; a percent-encoded byte can decode to anything.
        if not supplied or not supplied.isascii() or not secrets.compare_digest(supplied, app.state.auth.owner_token):
            event('token-sign-in', status=401)
            return sso.render_token_login_html(error='That token is not the owner token.', status_code=401)
        from starlette.responses import RedirectResponse
        resp = RedirectResponse(url='/', status_code=303)
        resp.headers['Cache-Control'] = 'no-store'
        resp.set_cookie(
            sso.SESSION_COOKIE,
            signin.mint_session_cookie(),
            max_age=sso.SESSION_TTL_S,
            httponly=True,
            secure=signin.origin.startswith('https://'),
            samesite='lax',
            path='/',
        )
        return resp

    @app.post('/auth/logout')
    async def owner_sso_logout():
        from starlette.responses import JSONResponse
        resp = JSONResponse({'status': 'signed_out'}, headers={'Cache-Control': 'no-store'})
        resp.delete_cookie(sso.SESSION_COOKIE, path='/')
        return resp

    @app.get('/', response_class=HTMLResponse)
    async def owner_console_html(request: Request):
        try:
            person = await app.state.auth.authenticate(request)
            request.state.principal = person
            require(request, 'owner')
        except Failure:
            accept = (request.headers.get('accept') or '').lower()
            if getattr(app.state, 'sso', None) is not None and 'text/html' in accept:
                return sso.render_login_html()
            if getattr(app.state, 'token_signin', None) is not None and 'text/html' in accept:
                return sso.render_token_login_html()
            raise
        snap = await ui.console_snapshot(
            app.state.pool,
            custody_store=getattr(app.state, 'custody', None),
            witness_store=getattr(app.state, 'witness', None),
        )
        return ui.render_console_html(snap)

    @app.get('/v1/owner/pairing-qr', response_model=dict, dependencies=[Depends(principal)])
    async def owner_pairing_qr(request: Request):
        require(request, 'owner')
        api_url = str(request.base_url).rstrip('/')
        face_url = (os.environ.get('ZAUM_FACE_URL') or api_url).rstrip('/')
        token = getattr(app.state.auth, 'owner_token', None) or ''
        payload: dict[str, str] = {'api': api_url, 'face': face_url}
        if token:
            payload['token'] = token
        svg = qr.render_qr_svg(json.dumps(payload, separators=(',', ':')))
        from fastapi.responses import JSONResponse
        return JSONResponse(
            {'api': api_url, 'face': face_url, 'has_token': bool(token), 'svg': svg},
            headers={'Cache-Control': 'no-store'},
        )

    def _oauth_signing_key() -> bytes:
        custody_store = getattr(app.state, 'custody', None)
        if custody_store is not None and getattr(custody_store, '_key', None):
            return custody_store._key
        tok = getattr(app.state.auth, 'owner_token', None) or 'local-oauth-state-key'
        return tok.encode('utf-8')

    @app.get('/v1/connectors', response_model=dict, dependencies=[Depends(principal)])
    async def list_connectors_route(request: Request):
        require(request, 'owner')
        items = await connectors.list_connectors(getattr(app.state, 'custody', None))
        from fastapi.responses import JSONResponse
        return JSONResponse({'connectors': items}, headers={'Cache-Control': 'no-store'})

    @app.post('/v1/connectors/{connector_id}/connect', response_model=dict, dependencies=[Depends(principal)])
    async def start_connector_connect(connector_id: str, request: Request):
        require(request, 'owner')
        body: dict = {}
        try:
            raw = await request.body()
            if raw:
                body = json.loads(raw)
        except Exception:
            body = {}
        base = str(request.base_url).rstrip('/')
        callback_url = f"{base}/me/{connector_id}/callback"
        res = connectors.start_connect(
            connector_id,
            callback_url=callback_url,
            signing_key=_oauth_signing_key(),
            return_scheme=body.get('return_scheme'),
        )
        from fastapi.responses import JSONResponse
        return JSONResponse(res, headers={'Cache-Control': 'no-store'})

    @app.get('/me/{connector_id}/callback', response_class=HTMLResponse)
    async def connector_oauth_callback(
        connector_id: str,
        request: Request,
        code: str = Query(default=''),
        state: str = Query(default=''),
        error: str = Query(default=''),
    ):
        from starlette.responses import RedirectResponse
        from urllib.parse import urlencode
        if error:
            return HTMLResponse(
                f"<!doctype html><html><body style='background:#0b0e14;color:#e6edf3;font-family:sans-serif;padding:40px;'>"
                f"<h2>Connection cancelled</h2><p>{error}</p><p><a href='/' style='color:#58a6ff;'>Back to Owner Console</a></p></body></html>",
                status_code=400,
                headers={'Cache-Control': 'no-store'},
            )
        if not code or not state:
            raise Failure(400, 'missing-oauth-params', 'Missing OAuth code or state')
        base = str(request.base_url).rstrip('/')
        callback_url = f"{base}/me/{connector_id}/callback"
        res = await connectors.finish_callback(
            connector_id,
            code=code,
            state=state,
            callback_url=callback_url,
            custody_store=getattr(app.state, 'custody', None),
            signing_key=_oauth_signing_key(),
        )
        ret_scheme = res.get('return_scheme')
        if ret_scheme:
            qs = urlencode({'connector': connector_id, 'status': 'connected'})
            return RedirectResponse(f"{ret_scheme}://connector-callback?{qs}", status_code=302)
        return HTMLResponse(
            f"<!doctype html><html><body style='background:#0b0e14;color:#e6edf3;font-family:sans-serif;padding:40px;'>"
            f"<h2>{res['name']} connected</h2>"
            f"<p>Encrypted credential saved in custody (v{res['version']}).</p>"
            f"<p><a href='/' style='color:#58a6ff;'>Return to Owner Console</a></p></body></html>",
            headers={'Cache-Control': 'no-store'},
        )

    @app.post('/v1/connectors/{connector_id}/disconnect', response_model=dict, dependencies=[Depends(principal)])
    async def disconnect_connector_route(connector_id: str, request: Request):
        require(request, 'owner')
        res = await connectors.disconnect_connector(connector_id, getattr(app.state, 'custody', None))
        from fastapi.responses import JSONResponse
        return JSONResponse(res, headers={'Cache-Control': 'no-store'})

    @app.get('/v1/funding/spend', response_model=Spend, dependencies=[Depends(principal)])
    async def spend(request: Request):
        person = require(request, 'inside')
        result = await models.read_spend(request, person.being)
        return json.loads(result.body)

    @app.get('/v1/funding', response_model=Funding, dependencies=[Depends(principal)])
    async def funding(request: Request):
        require(request, 'inside', 'owner')
        async with app.state.pool.acquire() as conn:
            return await envelope.inspect(conn)

    @app.post('/v1/funding/envelopes', response_model=Funding, status_code=201, dependencies=[Depends(principal)])
    async def open_funding(body: Envelope, request: Request):
        person = require(request, 'owner')
        async with app.state.pool.acquire() as conn, conn.transaction():
            # Serialize owner creates; the DB's unique index also protects old tooling.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('zaum.api.envelope_open'))")
            try:
                row = await envelope.open_envelope(conn, **body.model_dump(), set_by=person.subject)
            except allowances.Refused as error:
                raise Failure(409, 'funding', str(error)) from None
            except asyncpg.UniqueViolationError:
                raise Failure(409, 'funding', 'An installation envelope is already open') from None
        event('envelope-opened', status=201, actor=person.subject)
        return {'envelope': jsonable_encoder(row, custom_encoder={Decimal: str})}

    @app.put('/v1/funding/envelopes/{envelope_id}/notice', response_model=Funding,
             dependencies=[Depends(principal)])
    async def set_funding_notice(envelope_id: int, body: NoticeAmount, request: Request):
        person = require(request, 'owner')
        async with app.state.pool.acquire() as conn:
            result = await funding_notice.set_amount(conn, envelope_id, body.notice_usd)
        event('envelope-notice-set', status=200, actor=person.subject)
        return result

    @app.post('/v1/funding/stop', response_model=Funding, dependencies=[Depends(principal)])
    async def stop_funding(body: Stop, request: Request):
        person = require(request, 'owner')
        async with app.state.pool.acquire() as conn:
            try:
                row = await envelope.stop(conn, **body.model_dump(), actor=person.subject, surface='zaum-api/v1')
            except allowances.Refused as error:
                raise Failure(409, 'funding', str(error)) from None
        event('envelope-stopped', status=200, actor=person.subject)
        return {'envelope': jsonable_encoder(row, custom_encoder={Decimal: str})}

    def require_custody():
        store = getattr(app.state, 'custody', None)
        if store is None:
            raise Failure(503, 'custody-unavailable', 'Credential custody is not configured')
        return store

    @app.put('/v1/credentials/{name}', response_model=dict, dependencies=[Depends(principal)])
    async def put_credential(name: str, body: custody.CredentialPut, request: Request):
        person = require(request, 'outside')
        return await require_custody().put_credential(person.being, name, body)

    @app.get('/v1/credentials', response_model=list[dict], dependencies=[Depends(principal)])
    async def list_credentials(request: Request):
        person = require(request, 'outside', 'owner')
        return await require_custody().list_credentials(person.being if person.kind == 'outside' else None)

    @app.post('/v1/credentials/{name}/releases', response_model=dict, dependencies=[Depends(principal)])
    async def release_credential(name: str, body: custody.CredentialReleaseRequest, request: Request):
        person = require(request, 'outside')
        result = await require_custody().release_credential(person.being, name, body)
        from fastapi.responses import JSONResponse
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})

    @app.post('/v1/outside/action-requests', response_model=dict, dependencies=[Depends(principal)])
    async def request_outside_action(body: custody.ActionGateRequest, request: Request):
        person = require(request, 'outside')
        return await require_custody().request_action(person.being, body)

    @app.post('/v1/outside/action-requests/{request_id}/decision', response_model=dict, dependencies=[Depends(principal)])
    async def decide_outside_action(request_id: str, body: custody.ActionDecisionRequest, request: Request):
        person = principal(request)
        if person.kind != 'owner':
            raise Failure(
                403,
                'action-decision',
                'Only the owner principal may decide outside action requests or issue standing grants',
                cause='no_grant',
            )
        person = require(request, 'owner')
        return await require_custody().decide_action(request_id, f'{person.kind}:{person.subject}', body)

    @app.post('/v1/outside/actions', response_model=dict, dependencies=[Depends(principal)])
    async def report_outside_action(body: custody.OutsideActionReport, request: Request):
        person = require(request, 'outside')
        return await require_custody().report_action(person.being, body)

    @app.put('/v1/beings/{being}/outside-state', response_model=dict, dependencies=[Depends(principal)])
    async def update_outside_state(being: str, body: custody.OutsideStateUpdate, request: Request):
        person = require(request, 'owner', 'inside')
        if person.kind == 'inside' and person.being != 'prime':
            raise Failure(403, 'outside-state', 'Only the owner or Prime may sleep or wake an outside', cause='no_grant')
        return await require_custody().set_outside_state(being, f'{person.kind}:{person.subject}', body)

    def require_owner_ops():
        ops = getattr(app.state, 'owner_ops', None)
        if ops is None:
            ops = owner_ops.OwnerOps(app.state.pool, witness=getattr(app.state, 'witness', None), custody=getattr(app.state, 'custody', None))
        return ops

    @app.post('/v1/owner/factory-reset', response_model=dict, dependencies=[Depends(principal)])
    async def owner_factory_reset(body: owner_ops.FactoryResetRequest, request: Request):
        person = require(request, 'owner')
        return await require_owner_ops().factory_reset(person.subject, body)

    @app.get('/v1/owner/memory/{kind}', response_model=list[dict], dependencies=[Depends(principal)])
    async def owner_list_memory(kind: str, request: Request):
        require(request, 'owner')
        return await require_owner_ops().list_memory(kind)

    @app.patch('/v1/owner/memory/{kind}/{item_id}', response_model=dict, dependencies=[Depends(principal)])
    async def owner_patch_memory(kind: str, item_id: str, body: owner_ops.MemoryPatchRequest, request: Request):
        person = require(request, 'owner')
        return await require_owner_ops().patch_memory(kind, item_id, person.subject, body)

    @app.delete('/v1/owner/memory/{kind}/{item_id}', response_model=dict, dependencies=[Depends(principal)])
    async def owner_delete_memory(kind: str, item_id: str, request: Request, reason: str = Query(min_length=1)):
        person = require(request, 'owner')
        return await require_owner_ops().delete_memory(kind, item_id, person.subject, reason)

    @app.post('/v1/owner/export', response_model=dict, dependencies=[Depends(principal)])
    async def owner_export_kit(body: owner_ops.ExportRequest, request: Request):
        person = require(request, 'owner')
        return await require_owner_ops().export_sovereignty_kit(person.subject, body.reason)

    @app.post('/v1/owner/import', response_model=dict, dependencies=[Depends(principal)])
    async def owner_import_kit(body: owner_ops.ImportRequest, request: Request):
        person = require(request, 'owner')
        return await require_owner_ops().import_sovereignty_kit(
            person.subject, body.kit, require_confirmed=body.require_confirmed, reason=body.reason
        )

    @app.get('/v1/owner/checkpoints', response_model=list[dict], dependencies=[Depends(principal)])
    async def owner_list_checkpoints(request: Request):
        require(request, 'owner')
        from .checkpoints import list_checkpoints
        data_dir = Path(os.environ.get('ZAUM_DATA_DIR_CONTAINER', '/data'))
        return await asyncio.to_thread(list_checkpoints, data_dir)

    @app.post('/v1/owner/checkpoints', response_model=dict, status_code=201, dependencies=[Depends(principal)])
    async def owner_save_checkpoint(request: Request):
        person = require(request, 'owner')
        body = await request.json()
        label = str(body.get('label') or '').strip()
        note = str(body.get('note') or '').strip()
        include_kit = bool(body.get('include_sovereignty_kit', True))
        kit = None
        if include_kit:
            kit = await require_owner_ops().export_sovereignty_kit(person.subject, f'checkpoint:{label}')
        from .checkpoints import save_checkpoint
        data_dir = Path(os.environ.get('ZAUM_DATA_DIR_CONTAINER', '/data'))
        try:
            return await asyncio.to_thread(
                save_checkpoint,
                data_dir,
                label,
                note=note,
                actor=f'{person.kind}:{person.subject}',
                witness_store=getattr(app.state, 'witness', None),
                sovereignty_kit=kit,
                overwrite=bool(body.get('overwrite', False)),
            )
        except ValueError as exc:
            raise Failure(422, 'checkpoint-label', str(exc)) from None
        except FileExistsError as exc:
            raise Failure(409, 'checkpoint-exists', str(exc)) from None

    @app.post('/v1/owner/checkpoints/{label}/restore', response_model=dict, dependencies=[Depends(principal)])
    async def owner_restore_checkpoint(label: str, request: Request):
        person = require(request, 'owner')
        from .checkpoints import restore_checkpoint
        data_dir = Path(os.environ.get('ZAUM_DATA_DIR_CONTAINER', '/data'))
        try:
            return await asyncio.to_thread(
                restore_checkpoint,
                data_dir,
                label,
                actor=f'{person.kind}:{person.subject}',
                stash_current=True,
                witness_store=getattr(app.state, 'witness', None),
            )
        except ValueError as exc:
            raise Failure(422, 'checkpoint-label', str(exc)) from None
        except FileNotFoundError as exc:
            raise Failure(404, 'checkpoint-not-found', str(exc)) from None

    @app.get('/v1/owner/inference', response_model=dict, dependencies=[Depends(principal)])
    async def owner_list_inference(request: Request, result: Response):
        """List BYO inference providers and active model without ever returning raw API keys."""
        require(request, 'owner')
        from .inference_config import list_inference_providers
        data = await list_inference_providers(getattr(app.state, 'custody', None))
        result.headers['Cache-Control'] = 'no-store'
        return data

    @app.put('/v1/owner/inference/active', response_model=dict, dependencies=[Depends(principal)])
    async def owner_set_active_inference(request: Request):
        """Save the active Face provider & model ID for live hot-reload with zero restart."""
        require(request, 'owner')
        from .inference_config import save_model_config
        body = await request.json()
        try:
            saved = await asyncio.to_thread(
                save_model_config,
                os.environ.get('ZAUM_FACE_MEMORY_DIR', '/data/face_memory'),
                provider=str(body.get('provider') or ''),
                model=str(body.get('model') or ''),
            )
            event('owner-inference-selected', status=200, provider=saved['provider'], model=saved['model'])
            return saved
        except ValueError as exc:
            raise Failure(422, 'inference-config', str(exc)) from None

    @app.get('/v1/owner/experiments', response_model=dict, dependencies=[Depends(principal)])
    async def owner_list_experiments(request: Request, result: Response):
        """Return overlapping experiments with real per-variant and overall metrics."""
        require(request, 'owner')
        from .experiments import summarize_experiments
        data = await asyncio.to_thread(
            summarize_experiments,
            memory_dir=os.environ.get('ZAUM_FACE_MEMORY_DIR', '/data/face_memory'),
        )
        result.headers['Cache-Control'] = 'no-store'
        return data

    @app.put('/v1/owner/experiments/{experiment_id}', response_model=dict, dependencies=[Depends(principal)])
    async def owner_update_experiment(experiment_id: str, request: Request):
        """Pause, resume, or conclude an overlapping experiment."""
        require(request, 'owner')
        from .experiments import set_experiment_status
        body = await request.json()
        try:
            updated = await asyncio.to_thread(
                set_experiment_status,
                experiment_id,
                str(body.get('status') or ''),
                memory_dir=os.environ.get('ZAUM_FACE_MEMORY_DIR', '/data/face_memory'),
            )
            event('owner-experiment-updated', status=200, experiment_id=experiment_id, state=updated['status'])
            return updated
        except KeyError as exc:
            raise Failure(404, 'experiment-not-found', str(exc)) from None
        except ValueError as exc:
            raise Failure(422, 'experiment-status', str(exc)) from None

    @app.put('/v1/owner/inference/{provider}/key', response_model=dict, dependencies=[Depends(principal)])
    async def owner_set_inference_key(provider: str, request: Request):
        """Store a BYO inference API key encrypted in CustodyStore (never written plaintext)."""
        person = require(request, 'owner')
        from .inference_config import INFERENCE_PROVIDERS
        spec = INFERENCE_PROVIDERS.get(provider.strip().lower())
        if spec is None or not spec.custody_name:
            raise Failure(422, 'inference-provider', f'Provider {provider!r} does not accept an API key')
        custody_store = getattr(app.state, 'custody', None)
        if custody_store is None:
            raise Failure(503, 'custody-unavailable', 'Credential custody is not configured')
        body = await request.json()
        api_key = str(body.get('api_key') or '').strip()
        if not api_key:
            raise Failure(422, 'inference-key', 'api_key must be non-empty')
        rec = await custody_store.put_credential(
            being=None,
            name=spec.custody_name,
            value={'api_key': api_key, 'provider': spec.id},
            actor=f'{person.kind}:{person.subject}',
        )
        event('owner-inference-key-stored', status=200, provider=spec.id)
        return {'provider': spec.id, 'credential_name': spec.custody_name, 'version': rec.get('version'), 'stored': True}

    def require_soma():
        store = getattr(app.state, 'soma', None)
        if store is None:
            store = soma.SomaStore(app.state.pool, witness=getattr(app.state, 'witness', None))
        return store

    @app.post('/v1/soma/observations', response_model=dict, dependencies=[Depends(principal)])
    async def ingest_soma_observations(body: soma.SomaIngestBatch, request: Request):
        person = require(request, 'outside', 'owner')
        return await require_soma().ingest_batch(f'{person.kind}:{person.subject}', body)

    @app.get('/v1/soma/state', response_model=dict, dependencies=[Depends(principal)])
    async def read_soma_state(request: Request, device_id: str | None = None):
        require(request, 'owner', 'inside')
        return await require_soma().latest_state(device_id)

    def require_witness():
        store = getattr(app.state, 'witness', None)
        if store is None:
            raise Failure(503, 'witness-unavailable', '3d (the witness) is not configured')
        return store

    @app.get('/v1/witness/records', response_model=WitnessRecords, dependencies=[Depends(principal)])
    async def list_witness_records(
        request: Request,
        result: Response,
        kind: str | None = None,
        artifact_type: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ):
        """List what the owner can disclose: kinds, IDs and commits. Salts and entry bodies stay in the store."""
        person = require(request, 'owner')
        records = await asyncio.to_thread(
            lambda: require_witness().list_private_records(
                kind=kind,
                artifact_type=artifact_type,
                since=since,
                until=until,
            )
        )
        result.headers['Cache-Control'] = 'no-store'
        event('witness-records-listed', status=200, actor=person.subject)
        return {'records': records}

    @app.get('/v1/witness/pinch', response_model=dict, dependencies=[Depends(principal)])
    async def pinch_witness(
        request: Request,
        result: Response,
        kind: str | None = None,
        record_id: str | None = None,
        limit: int = Query(default=5, ge=1, le=20),
    ):
        """Verify recent or targeted 3d witness records (Ed25519, salted leaf, Merkle path, Bitcoin OTS)."""
        person = require(request, 'owner', 'inside', 'outside')
        store = require_witness()
        from witness.pinch import pinch_self
        report = await asyncio.to_thread(pinch_self, store.root, kind=kind, record_id=record_id, limit=limit)
        result.headers['Cache-Control'] = 'no-store'
        event('witness-pinched', status=200, actor=person.subject)
        return report

    @app.post('/v1/witness/receipts', response_model=dict, status_code=201, dependencies=[Depends(principal)])
    async def record_witness_receipt(request: Request, result: Response):
        """Commit an auth/validation attempt receipt into 3d for permanent timestamping."""
        person = require(request, 'owner', 'inside', 'outside')
        body = await request.json()
        kind = str(body.get('kind') or 'auth_validation').strip()
        record_id = str(body.get('record_id') or '').strip()
        outcome = str(body.get('outcome') or '').strip()
        if not record_id or outcome not in ('ok', 'denied', 'error'):
            raise Failure(422, 'witness-receipt', 'record_id and outcome (ok|denied|error) are required')
        from datetime import timezone as _tz
        recorded_at = datetime.now(_tz.utc).isoformat()
        record = {
            'id': record_id,
            'kind': kind,
            'record_id': record_id,
            'being': person.being,
            'actor_kind': person.kind,
            'actor': person.subject,
            'provider': str(body.get('provider') or ''),
            'outcome': outcome,
            'detail': str(body.get('detail') or ''),
            'occurred_at': str(body.get('occurred_at') or recorded_at),
            'recorded_at': recorded_at,
        }
        store = require_witness()
        commit, _ = await asyncio.to_thread(store.commit_tick, [record])
        commit_hash = commit.get('commit_hash')
        merkle_root = (commit.get('commit_body') or {}).get('merkle_root')
        result.headers['Cache-Control'] = 'no-store'
        event('witness-receipt-recorded', status=201, actor=person.subject)
        return {
            'kind': kind,
            'record_id': record_id,
            'being': person.being,
            'outcome': outcome,
            'commit_hash': commit_hash,
            'merkle_root': merkle_root,
            'recorded_at': recorded_at,
        }

    @app.post('/v1/witness/artifacts', response_model=dict, status_code=201, dependencies=[Depends(principal)])
    async def record_witness_artifact(request: Request, result: Response):
        """Seal a typed identity, credential-activation, or selfie-with-document digest into 3d.

        Raw media files, card numbers, PINs, and passport numbers stay strictly in the owner's
        private vault — only lowercase 64-hex SHA-256 digests and redacted metadata are committed.
        """
        person = require(request, 'owner', 'inside', 'outside')
        body = await request.json()
        import re as _re
        hex64 = _re.compile(r'^[0-9a-f]{64}$')
        type_re = _re.compile(r'^[a-z][a-z0-9_.-]{1,63}$')

        record_id = str(body.get('record_id') or '').strip()
        artifact_type = str(body.get('artifact_type') or '').strip()
        media_sha256 = str(body.get('media_sha256') or '').strip()
        credential_digest = str(body.get('credential_digest') or '').strip() or None
        linked_obs = str(body.get('linked_observation_hash') or '').strip() or None
        raw_links = body.get('linked_artifact_ids') or []
        if not isinstance(raw_links, list) or not all(isinstance(x, str) and x.strip() for x in raw_links):
            raise Failure(422, 'witness-artifact', 'linked_artifact_ids must be a list of non-empty strings')
        if not record_id or not type_re.match(artifact_type):
            raise Failure(422, 'witness-artifact', 'record_id and lowercase artifact_type are required')
        if not hex64.match(media_sha256):
            raise Failure(422, 'witness-artifact', 'media_sha256 must be a 64-char lowercase hex SHA-256 digest')
        if credential_digest is not None and not hex64.match(credential_digest):
            raise Failure(422, 'witness-artifact', 'credential_digest must be a 64-char lowercase hex SHA-256 digest')
        if linked_obs is not None and not hex64.match(linked_obs):
            raise Failure(422, 'witness-artifact', 'linked_observation_hash must be a 64-char lowercase hex SHA-256 digest')

        from datetime import timezone as _tz
        recorded_at = datetime.now(_tz.utc).isoformat()
        record = {
            'id': record_id,
            'kind': 'identity_artifact',
            'record_id': record_id,
            'artifact_type': artifact_type,
            'media_sha256': media_sha256,
            'credential_digest': credential_digest,
            'linked_observation_hash': linked_obs,
            'linked_artifact_ids': [x.strip() for x in raw_links],
            'issuer': str(body.get('issuer') or '').strip(),
            'note': str(body.get('note') or '').strip(),
            'being': person.being,
            'actor_kind': person.kind,
            'actor': person.subject,
            'captured_at': str(body.get('captured_at') or recorded_at),
            'recorded_at': recorded_at,
        }
        store = require_witness()
        commit, _ = await asyncio.to_thread(store.commit_tick, [record])
        commit_hash = commit.get('commit_hash')
        merkle_root = (commit.get('commit_body') or {}).get('merkle_root')
        result.headers['Cache-Control'] = 'no-store'
        event('witness-artifact-recorded', status=201, actor=person.subject)
        return {
            'kind': 'identity_artifact',
            'record_id': record_id,
            'artifact_type': artifact_type,
            'media_sha256': media_sha256,
            'commit_hash': commit_hash,
            'merkle_root': merkle_root,
            'recorded_at': recorded_at,
        }

    @app.post('/v1/witness/disclose', response_model=dict, dependencies=[Depends(principal)])
    async def disclose_witness_record(body: WitnessDisclosure, request: Request, result: Response):
        """Return one entry with its salt and Merkle path, checked by the same verifier a reader runs."""
        person = require(request, 'owner')
        store = require_witness()
        def export():
            bundle = export_disclosure(store, body.kind, body.record_id)
            verify_bundle(bundle)
            return bundle
        try:
            bundle = await asyncio.to_thread(export)
        except FileNotFoundError:
            raise Failure(404, 'witness-record', 'No witnessed record has this kind and ID') from None
        except VerificationError:
            raise Failure(500, 'witness-verification', 'The stored record fails verification; nothing was disclosed') from None
        result.headers['Cache-Control'] = 'no-store'
        event('witness-disclosed', status=200, actor=person.subject)
        return bundle

    # Middleware enforces auth even on docs and unknown routes. Describe the same contract.
    original = app.openapi
    def openapi():
        spec = original()
        spec['components']['securitySchemes'] = {
            'OutsideSVID': {'type': 'apiKey', 'in': 'header', 'name': 'Authorization',
                'description': 'SPIFFE <JWT-SVID>, verified by local SPIRE; no Matrix or owner fallback'},
            'MatrixToken': {'type': 'http', 'scheme': 'bearer', 'description': 'Inside token verified by Matrix whoami'},
            'HomeserverToken': {'type': 'http', 'scheme': 'bearer', 'description': 'Inbound hs_token; no AS routes implemented yet'}}
        for path, operations in spec['paths'].items():
            for operation in operations.values():
                if not isinstance(operation, dict):
                    continue
                operation['x-owner-authentication'] = 'Direct tailnet socket peer verified by tailscaled; approved owner devices only. No identity header is accepted.'
                operation['security'] = ([] if path in ('/healthz', '/auth/login', '/auth/callback', '/auth/logout', '/auth/token', '/privacy', '/terms', '/sms-opt-in') else
                    [{'OutsideSVID': []}] if path in ('/v1/identity', '/v1/dialogue/events', '/v1/outside/action-requests', '/v1/outside/actions') or path.startswith('/v1/credentials/') or (path == '/v1/dialogue' and operation is operations.get('post')) or (path == '/v1/credentials' and operation is operations.get('put')) else
                    [{'MatrixToken': []}, {'OutsideSVID': []}] if path == '/v1/dialogue' or path.startswith('/v1/model-calls') else
                    [{'MatrixToken': []}] if path.startswith(('/v1/model-calls', '/v1/memory/', '/v1/tools/', '/v1/inside-store/')) or path in ('/v1/funding/spend', '/v1/context') else
                    [{'MatrixToken': []}, {'OutsideSVID': []}, {}] if path in ('/v1/witness/pinch', '/v1/witness/receipts', '/v1/witness/artifacts') else
                    [{}] if path.startswith(('/v1/funding/', '/v1/owner/', '/v1/witness/', '/v1/console/')) or path in ('/status', '/v1/status', '/v1/console', '/', '/v1/outside/action-requests/{request_id}/decision') else
                    [{'OutsideSVID': []}, {}] if path in ('/v1/credentials', '/v1/soma/observations') else
                    [{'MatrixToken': []}, {}] if path in ('/v1/funding', '/v1/beings/{being}/outside-state', '/v1/soma/state') else
                    [{'MatrixToken': []}, {}, {'HomeserverToken': []}, {'OutsideSVID': []}])
                for code, result in operation.get('responses', {}).items():
                    if code.isdigit() and int(code) >= 400:
                        result['content'] = {'application/problem+json': {'schema': {'$ref': '#/components/schemas/Problem'}}}
        return spec
    app.openapi = openapi
    inside_store.install(app)
    return app


app = create_app()
