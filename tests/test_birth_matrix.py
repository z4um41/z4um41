"""Birth account/room operations against a disposable real homeserver."""
import asyncio
import os
from urllib.parse import quote

import httpx
import pytest
from api.birth import MatrixBirth, Conversation, provenance
from api.dialogue import Dialogue, Pair, Settings
from tests.being_registry_fixture import StaticRegistry


@pytest.mark.skipif('ZAUM_PAIR_TEST_ORIGIN' not in os.environ, reason='requires disposable Tuwunel')
def test_birth_matrix_protocol_and_provenance():
    async def run():
        settings = Settings(timeout_s=5,page_size=10,poll_interval_s=.1,max_wait_s=2,pairs={})
        async with httpx.AsyncClient() as http:
            registry = StaticRegistry({})
            d = Dialogue(http, os.environ['ZAUM_PAIR_TEST_ORIGIN'], os.environ['ZAUM_PAIR_TEST_TOKEN'], settings, registry)
            provider = MatrixBirth(d)
            parent_in, parent_out, indexer = '@parent:pair.test', '@zaum-outside-parent:pair.test', '@indexer:pair.test'
            for user in (parent_in,parent_out,indexer):
                await provider.account(user)
            room = await provider.room(parent_out,'zaum-pair-parent','pair.test',[parent_in,indexer])
            for user in (parent_in,indexer):
                await provider.request(user,'POST','/join/'+quote(room,safe=''),{})
            registry.registered_pairs['parent'] = Pair(inside=parent_in,outside=parent_out,room=room,indexer=indexer)
            _, sent = await provider.request(parent_out,'PUT','/rooms/'+quote(room,safe='')+'/send/m.room.message/birth-source',
                                            {'msgtype':'m.text','body':'Create my child from this conversation'})
            origin = await provenance(d,'parent',Conversation(room_id=room,event_id=sent['event_id']))
            assert origin['sender'] == parent_out
            inside, outside = '@zaum-inside-child:pair.test', '@zaum-outside-child:pair.test'
            for _ in range(2):
                await provider.account(inside)
                await provider.account(outside)
                pair_room = await provider.room(outside,'zaum-pair-child','pair.test',[inside,indexer])
                await provider.request(inside,'POST','/join/'+quote(pair_room,safe=''),{})
                parent_room = await provider.room(inside,'zaum-parent-child','pair.test',[parent_in,indexer])
            _, joined = await provider.request(outside,'GET','/joined_rooms')
            assert joined['joined_rooms'] == [pair_room]
            assert pair_room != parent_room
    asyncio.run(run())
