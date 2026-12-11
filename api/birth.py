"""Conversation provenance checked against Matrix, never accepted from model claims."""
import asyncpg
import hashlib
import json
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from .problems import Failure


class Conversation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    room_id: str = Field(pattern=r'^!.+$')
    event_id: str = Field(pattern=r'^\$.+$')


async def provenance(dialogue, parent, source: Conversation):
    pair = await dialogue.registry.pair(parent)
    if source.room_id != pair.room:
        raise Failure(403, 'birth-conversation', 'Birth must name the parent pair conversation', cause='no_grant')
    await dialogue.check(pair)
    event = await dialogue.matrix(pair, 'GET', '/rooms/' + quote(pair.room, safe='') +
                                  '/event/' + quote(source.event_id, safe=''))
    content = event.get('content', {})
    if (event.get('event_id') != source.event_id or event.get('room_id') != pair.room
            or event.get('type') != 'm.room.message' or event.get('sender') not in (pair.inside, pair.outside)
            or type(event.get('origin_server_ts')) is not int or event['origin_server_ts'] < 0
            or not isinstance(content.get('body'), str) or not content['body'].strip()):
        raise Failure(422, 'birth-conversation', 'Birth source must be an intact member message in the pair room')
    return {'room_id': pair.room, 'event_id': source.event_id, 'sender': event['sender'],
            'origin_server_ts': event['origin_server_ts'],
            'content_sha256': hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False,
                separators=(',', ':')).encode()).hexdigest()}


class Outside(BaseModel):
    model_config = ConfigDict(extra='forbid')
    issuer: str = Field(min_length=1)
    subject: str = Field(min_length=1)


class Birth(BaseModel):
    model_config = ConfigDict(extra='forbid')
    operation: str = Field(pattern=r'^[A-Za-z0-9._:-]{1,200}$')
    being: str = Field(pattern=r'^[a-z][a-z0-9_]{0,62}$')
    parent: str = Field(pattern=r'^[a-z][a-z0-9_]{0,62}$')
    conversation: Conversation
    outside_identity: Outside | None = None
    run_mode: Literal["always"] = "always"


async def authorize(request, person, body):
    """Apply current identity grants; birth execution does not receive caller credentials."""
    if person.kind == 'owner':
        return
    if person.kind != 'inside' or person.being != body.parent:
        raise Failure(403, 'birth-parent', 'Only the owner or the parent inside can request birth', cause='no_grant')
    from lifecycle.tool_grants import active
    from inside.extensions import definition_sha256
    from inside.birth import DEFINITION
    import runtime_config
    from .context_store import ContextStore
    pool, tenant = await request.app.state.reads.store_resources(person.being)
    async with ContextStore(pool, tenant).connection() as conn:
        grants = await active(conn, installation=runtime_config.installation()['name'], being=person.being)
    if not any(g['tool'] == 'birth_being' and g['definition_sha256'] == definition_sha256(DEFINITION) for g in grants):
        raise Failure(403, 'birth-grant', 'No current grant for birth_being', cause='no_grant')


def resolve_identity(body, person, settings):
    derived = Outside(issuer=settings.issuer, subject=f'spiffe://{settings.trust_domain}/outside/{body.being}')
    if body.outside_identity is not None and person.kind != 'owner' and body.outside_identity != derived:
        raise Failure(403, 'birth-outside', 'Only the owner may select another outside identity', cause='no_grant')
    return body.model_copy(update={'outside_identity': body.outside_identity or derived})


async def create(request, person, body):
    await authorize(request, person, body)
    if body.being == body.parent:
        raise Failure(422, 'birth-parent', 'A being cannot be its own parent')
    from urllib.parse import urlsplit
    settings = request.app.state.auth.outside.settings
    body = resolve_identity(body, person, settings)
    try:
        parsed = urlsplit(body.outside_identity.subject)
    except ValueError:
        raise Failure(422, 'birth-outside', 'Outside subject is not a valid platform identity') from None
    if (body.outside_identity.issuer != settings.issuer or parsed.scheme != 'spiffe'
            or parsed.netloc != settings.trust_domain or not parsed.path or parsed.query or parsed.fragment):
        raise Failure(422, 'birth-outside', 'Outside identity must use the configured platform issuer and trust domain')
    dialogue = request.app.state.dialogue
    origin = await provenance(dialogue, body.parent, body.conversation)
    parent = await dialogue.registry.pair(body.parent)
    server = parent.inside.split(':', 1)[1]
    inside = '@zaum-child-' + body.being + ':' + server
    actor = person.kind + ':' + person.subject
    payload = json.dumps(body.model_dump(), sort_keys=True, separators=(',', ':'))
    async with request.app.state.pool.acquire() as conn:
        # Session lock spans remote effects; the durable row and Matrix aliases survive a crash.
        if not await conn.fetchval("SELECT pg_try_advisory_lock(hashtext('birth:' || $1))", body.being):
            raise Failure(409, 'birth-busy', 'This birth is already being applied')
        try:
            row = await conn.fetchrow('SELECT * FROM api.births WHERE being=$1', body.being)
            if row is not None:
                recorded = json.loads(row['request'])
                comparison = body.model_dump()
                if 'run_mode' not in recorded:
                    comparison.pop('run_mode')  # Old births remain unstarted history.
                if row['actor'] != actor or recorded != comparison:
                    raise Failure(409, 'birth-conflict', 'This being already has a different birth request')
                if json.loads(row['provenance']) != origin:
                    raise Failure(409, 'birth-conversation', 'The recorded birth source has changed')
                if row['result'] is not None:
                    return {**json.loads(row['result']), 'outside_identity': body.outside_identity.model_dump()}
                if row['inside_id'] != inside:
                    raise Failure(409, 'birth-legacy-pending', 'Pending legacy birth needs explicit repair; no new identity issued')
            else:
                if await conn.fetchval('SELECT 1 FROM api.beings WHERE being=$1', body.being):
                    raise Failure(409, 'birth-existing', 'This being is already registered')
                if await conn.fetchval('SELECT 1 FROM api.outside_identities WHERE issuer=$1 AND subject=$2',
                                      body.outside_identity.issuer, body.outside_identity.subject):
                    raise Failure(409, 'birth-outside', 'Outside identity is already registered')
                await conn.execute('INSERT INTO api.births (being,parent,operation,actor,request,provenance,inside_id) '
                    'VALUES ($1,$2,$3,$4,$5::jsonb,$6::jsonb,$7)', body.being, body.parent, body.operation, actor,
                    payload, json.dumps(origin), inside)
            outside = '@zaum-outside-' + body.being + ':' + server
            sender = '@zaum-pair:' + server
            registered = await request.app.state.provisioner.call('register', body.being, body.operation)
            if registered != {'inside': inside}:
                raise Failure(502, 'birth-provisioner', 'Provisioner returned another identity')
            resources = MatrixBirth(dialogue)
            prepared = await conn.fetchrow('SELECT origin FROM api.child_processes WHERE being=$1', body.being)
            if prepared is None:
                await resources.account(outside)
                pair_room = await resources.room(outside, 'zaum-pair-' + body.being, server, [inside, parent.indexer])
                parent_room = await resources.room(sender, 'zaum-parent-' + body.being, server, [inside, parent.inside, parent.indexer])
                _, joined = await resources.request(outside, 'GET', '/joined_rooms')
                if set(joined['joined_rooms']) != {pair_room}:
                    raise Failure(409, 'birth-room', 'Outside is joined to rooms beyond its pair')
                await authorize(request, person, body)
                if await provenance(dialogue, body.parent, body.conversation) != origin:
                    raise Failure(409, 'birth-conversation', 'Birth source changed during provisioning')
                result = {'being': body.being, 'parent': body.parent, 'state': 'registered', 'inside': inside,
                    'outside': outside, 'room': pair_room, 'parent_room': parent_room, 'run_mode': body.run_mode,
                    'actor': actor, 'provenance': origin, 'outside_identity': body.outside_identity.model_dump()}
                from .inside_birth import initialize
                async with conn.transaction():
                    await conn.execute('INSERT INTO api.beings (being,inside,outside,room,indexer,registered_by) '
                        'VALUES ($1,$2,$3,$4,$5,$6)', body.being, inside, outside, pair_room, parent.indexer, actor)
                    await conn.execute('INSERT INTO api.outside_identities (issuer,subject,being,registered_by,reason) '
                        'VALUES ($1,$2,$3,$4,$5)', body.outside_identity.issuer, body.outside_identity.subject,
                        body.being, actor, 'Conversation birth: ' + body.operation)
                    await initialize(request, conn, body, result, actor)
            else:
                result = json.loads(prepared['origin'])
            # The creator stays until the child has joined and claims the room (claim, below).
            process = await request.app.state.provisioner.call('start', body.being, body.operation)
            if process.get('inside') != inside or not process.get('container_id'):
                raise Failure(502, 'birth-provisioner', 'Provisioner returned no independent process')
            async with conn.transaction():
                await conn.execute('UPDATE api.child_processes SET started_at=COALESCE(started_at,clock_timestamp()),process=$2::jsonb WHERE being=$1', body.being,json.dumps(process))
                await conn.execute('UPDATE api.births SET result=$2::jsonb, completed_at=clock_timestamp(), '
                                   'failure=NULL WHERE being=$1', body.being, json.dumps(result))
            return result
        except Exception as error:
            code = error.code if isinstance(error, Failure) else type(error).__name__
            await conn.execute('UPDATE api.births SET failure=$2 WHERE being=$1 AND result IS NULL',
                               body.being, code)
            if isinstance(error, asyncpg.UniqueViolationError):
                raise Failure(409, 'birth-conflict', 'Birth operation or outside identity is already reserved') from None
            raise
        finally:
            await conn.execute("SELECT pg_advisory_unlock(hashtext('birth:' || $1))", body.being)


async def claim(request, person):
    """A child that has joined its parent room has the creator hand the room over and leave."""
    dialogue = request.app.state.dialogue
    async with request.app.state.pool.acquire() as conn:
        row = await conn.fetchrow('SELECT a.origin, b.inside, r.parent FROM api.child_processes a '
            'JOIN api.beings b USING (being) JOIN api.births r USING (being) WHERE a.being=$1', person.being)
    if row is None or row['inside'] != person.subject:
        raise Failure(403, 'birth-room', 'Inside has no recorded birth', cause='no_grant')
    origin = json.loads(row['origin'])
    parent = await dialogue.registry.pair(row['parent'])
    sender = '@zaum-pair:' + person.subject.split(':', 1)[1]
    await MatrixBirth(dialogue).handoff(sender, origin['parent_room'], [person.subject, parent.inside])
    return {'parent_room': origin['parent_room']}


class MatrixBirth:
    def __init__(self, dialogue):
        self.dialogue = dialogue

    async def request(self, user, method, path, body=None, accepted=(200,)):
        import httpx
        try:
            response = await self.dialogue.http.request(method, self.dialogue.homeserver + '/_matrix/client/v3' + path,
                headers={'Authorization': 'Bearer ' + self.dialogue.token}, params={'user_id': user}, json=body,
                timeout=self.dialogue.settings.timeout_s)
        except httpx.HTTPError:
            raise Failure(503, 'birth-matrix', 'Matrix birth request failed; retry the same birth operation') from None
        if response.status_code not in accepted:
            raise Failure(502, 'birth-matrix', f'Matrix birth request returned HTTP {response.status_code}')
        try:
            value = response.json()
        except ValueError:
            raise Failure(502, 'birth-matrix', 'Matrix returned an invalid response') from None
        if not isinstance(value, dict):
            raise Failure(502, 'birth-matrix', 'Matrix returned an invalid response')
        return response.status_code, value

    async def account(self, user):
        status, result = await self.request(user, 'POST', '/register', {
            'type': 'm.login.application_service', 'username': user[1:].split(':', 1)[0], 'inhibit_login': True},
            accepted=(200, 400))
        if status == 400 and result.get('errcode') != 'M_USER_IN_USE':
            raise Failure(502, 'birth-matrix', 'Matrix refused birth account registration')
        _, current = await self.request(user, 'GET', '/account/whoami')
        if current.get('user_id') != user:
            raise Failure(502, 'birth-matrix', 'Matrix returned another birth identity')

    async def handoff(self, creator, room, owners):
        """The creator gives the room to its owners and leaves. It never waits.

        Synapse refuses every join to a room nobody is in, so a member must already have joined.
        """
        _, joined = await self.request(creator, 'GET', '/joined_rooms')
        if room not in joined['joined_rooms']:
            return
        target = '/rooms/' + quote(room, safe='')
        _, members = await self.request(creator, 'GET', target + '/joined_members')
        if not set(members['joined']) - {creator}:
            raise Failure(409, 'birth-room', 'No invited member has joined the parent room')
        _, powers = await self.request(creator, 'GET', target + '/state/m.room.power_levels')
        powers['users'].update({owner: 100 for owner in owners})
        await self.request(creator, 'PUT', target + '/state/m.room.power_levels', powers)
        await self.request(creator, 'POST', target + '/leave', {})

    async def room(self, creator, local_alias, server, members):
        alias = '#' + local_alias + ':' + server
        status, found = await self.request(creator, 'GET', '/directory/room/' + quote(alias, safe=''), accepted=(200, 404))
        if status == 404:
            _, found = await self.request(creator, 'POST', '/createRoom', {'room_alias_name': local_alias,
                'preset': 'private_chat', 'creation_content': {'m.federate': False}, 'invite': members})
        room = found['room_id']
        _, state = await self.request(creator, 'GET', '/rooms/' + quote(room, safe='') + '/members')
        active = {e['state_key']: e['content']['membership'] for e in state['chunk']
                  if e['type'] == 'm.room.member' and e['content']['membership'] in ('invite', 'join')}
        if set(active) != {creator, *members} or active.get(creator) != 'join':
            raise Failure(409, 'birth-room', 'Existing birth room has different membership')
        return room


async def inspect(request, person, being):
    async with request.app.state.pool.acquire() as conn:
        row = await conn.fetchrow('SELECT * FROM api.births WHERE being=$1', being)
    if row is None:
        raise Failure(404, 'birth-missing', 'No conversation birth is recorded for this being')
    if person.kind != 'owner' and (person.kind != 'inside' or person.being not in (being, row['parent'])):
        raise Failure(403, 'birth-access', 'This birth belongs to another being', cause='no_grant')
    return {'being': being, 'parent': row['parent'], 'actor': row['actor'],
            'requested_at': row['requested_at'].isoformat(),
            'state': 'registered' if row['result'] is not None else 'pending',
            'failure': row['failure'], 'request': json.loads(row['request']),
            'provenance': json.loads(row['provenance']),
            'result': {**json.loads(row['result']), 'outside_identity': json.loads(row['request'])['outside_identity']}
            if row['result'] is not None else None}
