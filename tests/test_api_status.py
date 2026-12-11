"""Owner-only HTTP status, explicit unreadable sections and escaped HTML; no live refusals."""
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from api import status
from tests.test_zaum_api import application, client, AUTH, problem

SETTINGS = status.Settings(recent_limit=20, timeout_s=5)
NOW = datetime(2026, 11, 29, tzinfo=timezone.utc)
TURN = {'id': 3, 'work_id': 7, 'started_at': NOW, 'ended_at': NOW, 'outcome': 'failed',
        'error': '<script>private failure</script>'}
RECORDS = {'last_turn': TURN, 'recent_failures': [TURN], 'recent_stops': []}


def document():
    return status.Status(observed_at=NOW, recent_limit=20, beings={'prime': {
        'turns': {'value': RECORDS, 'error': None}}},
        funding={'value': {'open_envelope': None, 'latest_envelope': None}, 'error': None})


def configured():
    app = application()
    app.state.reads = object()
    app.state.pool = object()
    app.state.status_settings = SETTINGS
    return app


def test_owner_sees_recorded_failure_as_data_and_escaped_page():
    app = configured()
    with patch('api.status.read', AsyncMock(return_value=document())) as read, client(app, owner=True) as c:
        data = c.get('/v1/status')
        assert data.status_code == 200
        assert set(data.json()['beings']['prime']) == {'turns'}
        assert '<h3>Process</h3>' not in c.get('/status').text
        assert data.json()['beings']['prime']['turns']['value']['last_turn']['work_id'] == 7
        page = c.get('/status')
        assert page.status_code == 200
        assert '<script>private' not in page.text
        assert '&lt;script&gt;private failure&lt;/script&gt;' in page.text
        assert 'No envelope is open.' in page.text
        assert 'connections' not in page.text.lower() and 'sign-in' not in page.text.lower()
        assert data.headers['cache-control'] == page.headers['cache-control'] == 'no-store'
        assert "frame-ancestors 'none'" in page.headers['content-security-policy']
        assert read.await_count == 3


@pytest.mark.parametrize('path', ['/status', '/v1/status'])
def test_non_owner_is_refused_without_reading_stores(path, capsys):
    app = configured()
    with patch('api.status.read', AsyncMock()) as read:
        with client(app) as c:
            problem(c.get(path), 401)
            problem(c.get(path, headers=AUTH), 403)
            problem(c.get(path, headers={'Authorization': 'Bearer hs-secret'}), 403)
        with client(app, owner=True) as c:
            problem(c.get(path, headers=AUTH), 403)  # Matrix identity never becomes owner.
        assert capsys.readouterr().err.count('zaum.refusal ') == 4
        read.assert_not_awaited()


def test_unreadable_sections_have_error_and_no_substitute():
    import asyncio
    class Pool:
        def acquire(self):
            raise OSError('private connection credentials must not escape')
    async def run():
        with patch('api.status.turns', AsyncMock(return_value=RECORDS)):
            return await status.read(object(), Pool(), ['prime'], SETTINGS)
    data = asyncio.run(run())
    assert data.beings['prime'].turns.value.last_turn.id == 3
    assert data.funding.value is None and data.funding.error['type'] == 'OSError'
    rendered = status.page(data)
    assert 'Unreadable:' in rendered and 'private connection' not in rendered
    assert 'No envelope is open.' not in rendered


def test_e2e_last_turn_check_uses_same_status_document():
    from tools.e2e.status import check
    from tools.e2e.common import BEING
    data = document()
    data.beings[BEING] = data.beings.pop('prime')
    data.beings[BEING].turns.value.last_turn.outcome = 'ended'
    data.beings[BEING].turns.value.last_turn.error = None
    assert check(data, 'work:7')['turn_id'] == 3
    with pytest.raises(ValueError, match='does not match'):
        check(data, 'work:8')


def test_open_funding_displays_spend_without_inventing_zeroes():
    data = document()
    money = {'id': 16, 'state': 'open', 'ended': False, 'max_usd': '20.000000',
             'settled_usd': '1.500000', 'reserved_usd': '0.250000', 'unknown_usd': '0.500000',
             'left_usd': '17.750000', 'ends_at': NOW.isoformat(), 'attempts': 12, 'tool_executions': 3}
    data.funding.value = {'open_envelope': money, 'latest_envelope': money}
    page = status.page(data)
    assert 'No envelope is open.' not in page
    assert '1.500000' in page and '17.750000' in page and 'unknown usd' in page



def test_unreadable_turns_do_not_hide_readable_funding():
    import asyncio
    from contextlib import asynccontextmanager
    class Pool:
        @asynccontextmanager
        async def acquire(self):
            yield self
    with patch('api.status.turns', AsyncMock(side_effect=OSError('private SQL'))), \
         patch('api.status.envelope.inspect', AsyncMock(return_value={'envelope': None})):
        data = asyncio.run(status.read(object(), Pool(), ['prime'], SETTINGS))
    assert data.beings['prime'].turns.value is None
    assert data.beings['prime'].turns.error['type'] == 'OSError'
    assert data.funding.value == {'open_envelope': None, 'latest_envelope': None}
    assert data.funding.error is None
    rendered = status.page(data)
    assert 'Unreadable:' in rendered and 'private SQL' not in rendered
    assert 'No envelope is open.' in rendered
