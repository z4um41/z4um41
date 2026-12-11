"""Use actual PostgreSQL recovery receipts at the runtime interpretation boundary."""
import json

import work_stops
from apis.being.app import _with_recovery, _work
from lifecycle import work_recovery
from tests import test_owner_work_recovery as receipt_tests


class RuntimeReceiptTest(receipt_tests.OwnerWorkRecoveryTest):
    async def test_database_receipt_lifts_only_the_stop_it_names(self):
        for kind in work_stops.KINDS:
            with self.subTest(kind=kind):
                detail = {kind: {'error': 'über € budget', 'n': 1.50, 'big': 1e20}}
                wid = await self.stopped(steps=[{'model': {}}, detail])
                row = await self.pg.fetchrow('SELECT * FROM being.work WHERE id=$1', wid)
                before = _work(row, [], await _with_recovery(self.pg, row))
                assert work_stops.active(before) == (2, detail)
                [seen] = [w for w in await work_recovery.inspect(self.owner, 'outside') if w['work'] == wid]
                await work_recovery.reopen(self.owner, work=wid, side='outside',
                                          stop_sha256=seen['stop_sha256'], operation=f'host:{kind}',
                                          actor='owner', surface='host:test', reason='inspect and retry')
                row = await self.pg.fetchrow('SELECT * FROM being.work WHERE id=$1', wid)
                recovered = _work(row, [], await _with_recovery(self.pg, row))
                assert work_stops.active(recovered) is None
                assert recovered['steps'] == before['steps']
                # The resumed loop can fail again with identical content, without losing its old stop.
                await self.pg.execute("UPDATE being.work SET steps=steps || $2::jsonb, state='failed', "
                                      "finished_at=clock_timestamp() WHERE id=$1", wid, json.dumps([detail]))
                row = await self.pg.fetchrow('SELECT * FROM being.work WHERE id=$1', wid)
                again = _work(row, [], await _with_recovery(self.pg, row))
                assert again['recovery'] == recovered['recovery']
                assert work_stops.active(again) == (3, detail)
