"""Broker enabled metered inside tools without a legacy HTTP service hop."""
import runtime_config
from inside.memory_tool import SEARCH_MEMORY
from inside.extensions import definition_sha256
from lifecycle.tool_grants import active
from . import memory as memory_reads
from .problems import Failure, event


async def call(request, person, tool, body):
    if tool != 'search_memory':
        raise Failure(404, 'tool-unknown', 'This tool is not brokered by the Zaum API')
    cfg, pool, tenant, _ = await request.app.state.reads.context_resources(person)
    if cfg['matrix_id'] != person.subject:
        raise Failure(500, 'tool-identity', 'Tool configuration differs from the registered identity')
    from .context_store import ContextStore
    async with ContextStore(pool, tenant).connection() as conn:
        grants = await active(conn, installation=runtime_config.installation()['name'], being=person.being)
        if not any(g['tool'] == tool and g['definition_sha256'] == definition_sha256(SEARCH_MEMORY) for g in grants):
            raise Failure(403, 'tool-grant', 'No current grant for this tool definition', cause='no_grant')
        work = await conn.fetchval("SELECT id FROM being.work WHERE id=$1 AND side='inside'",
                                   int(body.work_ref.split(':')[1]))
        if work is None:
            raise Failure(403, 'tool-work', 'Work does not belong to this inside', cause='no_grant')
    memory = await request.app.state.reads.memory(request)
    try:
        # Reuse the durable embedding operation: admit/start/finish, result replay,
        # uncertain-outcome refusal, current room grants and caller membership.
        payload = body.model_dump(exclude={'work_ref'}, exclude_unset=True)
        selected = payload.pop('mode', 'meaning')
        from history.memory_modes import mode, read
        arguments = {'mode': selected, **{k: v for k, v in payload.items() if k != 'operation'}}
        try:
            mode(arguments)
            if selected == 'meaning':
                result = await memory_reads.search(memory, person, payload, body.work_ref)
            else:
                from inside.matrix import Matrix
                matrix = Matrix(request.app.state.auth.homeserver,
                    request.headers['authorization'].split(' ', 1)[1], person.subject)
                try:
                    result = await read(matrix, ContextStore(pool, tenant),
                        memory_reads.ContextMemory(memory, person, body.work_ref), arguments)
                    result['as'] = person.subject
                finally:
                    await matrix.http.aclose()
        except PermissionError as error:
            raise Failure(403, 'memory-access', str(error), cause='no_grant') from error
        except ValueError as error:
            raise Failure(422, 'memory-mode', str(error)) from error
        event('tool-call-completed', status=200, actor=person.subject, work_ref=body.work_ref)
        return result
    finally:
        await memory.close()
