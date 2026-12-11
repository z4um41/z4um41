from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.test_zaum_api import application, client, AUTH, problem


def test_only_owner_sets_amount_and_get_returns_it():
    app = application()
    conn = object()
    @asynccontextmanager
    async def acquire():
        yield conn
    app.state.pool = SimpleNamespace(acquire=acquire)
    document = {'envelope': {'id': 18, 'notice_usd': '5.000000',
                             'spend_usd': '2.00', 'spend_basis': 'settled+reserved+unknown'}}
    with patch('api.funding_notice.set_amount', AsyncMock(return_value=document)) as set_amount, \
         patch('apis.model.envelope.inspect', AsyncMock(return_value=document)), client(app, owner=True) as c:
        assert c.put('/v1/funding/envelopes/18/notice', json={'notice_usd': '5.00'}).json() == document
        set_amount.assert_awaited_once_with(conn, 18, Decimal('5.00'))
        assert c.get('/v1/funding').json() == document
        problem(c.put('/v1/funding/envelopes/18/notice', json={'notice_usd': '-1'}), 422)
        problem(c.put('/v1/funding/envelopes/18/notice', headers=AUTH, json={'notice_usd': '5'}), 403)
        assert set_amount.await_count == 1
