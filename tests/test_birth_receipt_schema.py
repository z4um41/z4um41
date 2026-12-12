"""The client validates the receipt the API actually returns for a birth."""
import pytest
from pydantic import TypeAdapter, ValidationError

from api.schemas import BirthReceipt

RECEIPT = {'being': 'child', 'parent': 'parent', 'state': 'registered', 'inside': '@zaum-child-child:test',
           'outside': '@zaum-outside-child:test', 'room': '!pair', 'parent_room': '!parent',
           'actor': 'inside:@parent:test',
           'provenance': {'room_id': '!r', 'event_id': '$e', 'sender': '@o:test', 'origin_server_ts': 1,
                          'content_sha256': 'a' * 64},
           'outside_identity': {'issuer': 'spiffe://test', 'subject': 'spiffe://test/outside/child'}}


def test_receipt_with_run_mode_is_accepted():
    assert TypeAdapter(BirthReceipt).validate_python({**RECEIPT, 'run_mode': 'always'}).run_mode == 'always'


def test_receipt_recorded_before_run_modes_is_accepted():
    assert TypeAdapter(BirthReceipt).validate_python(RECEIPT).run_mode is None


def test_unknown_run_mode_is_refused():
    with pytest.raises(ValidationError):
        TypeAdapter(BirthReceipt).validate_python({**RECEIPT, 'run_mode': 'on_demand'})
