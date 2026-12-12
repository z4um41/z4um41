"""Reject unsafe sockets and API Funnel routes without contacting real services."""
import copy
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest

LOADER = SourceFileLoader('api_exposure', str(Path(__file__).resolve().parents[1]/'deploy/api-exposure-check'))
SPEC = spec_from_loader(LOADER.name, LOADER)
MODULE = module_from_spec(SPEC)
LOADER.exec_module(MODULE)
INVENTORY = {'host': 'homehost', 'api_ports': {'8489': 'prime', '8484': 'memory'}}
STATUS = {'BackendState': 'Running', 'Self': {'HostName': 'homehost',
          'TailscaleIPs': ['100.100.0.1', 'fd7a:115c:a1e0::100:2']}}
SOCKETS = 'tcp LISTEN 0 128 127.0.0.1:8489 0.0.0.0:*\n'


def check(sockets=SOCKETS, serve=None, funnel=None, status=STATUS):
    return MODULE.check(INVENTORY, status, sockets, serve or {}, funnel or {})


@pytest.mark.parametrize('address', ['127.0.0.1', '[::1]', '100.100.0.1%tailscale0',
                                     '[fd7a:115c:a1e0::100:2]%tailscale0'])
def test_private_listener(address):
    assert check(f'tcp LISTEN 0 128 {address}:8489 *:*')['ok']


@pytest.mark.parametrize('address', ['0.0.0.0', '[::]', '*', '192.168.1.10', '8.8.8.8', '100.100.0.2'])
@pytest.mark.parametrize('protocol', ['tcp', 'udp'])
def test_nonprivate_listener(address, protocol):
    assert not check(f'{protocol} LISTEN 0 128 {address}:8489 *:*')['ok']


def test_local_only_memory_api_is_also_checked():
    assert not check('tcp LISTEN 0 128 0.0.0.0:8484 *:*')['ok']


def test_unrelated_ssh_listener_and_stopped_api_are_not_health_failures():
    result = check('tcp LISTEN 0 128 0.0.0.0:22 *:*')
    assert result['ok']
    assert not result['listeners']['8489']['listening']


@pytest.mark.parametrize('nested', [False, True])
@pytest.mark.parametrize('forward', [False, True])
def test_funnel_remapped_to_api(nested, forward):
    config = {'AllowFunnel': {'host:443': True}}
    if forward:
        config['TCP'] = {'443': {'TCPForward': '127.0.0.1:8489'}}
    else:
        config['Web'] = {'host:443': {'Handlers': {'/api': {'Proxy': 'http://127.0.0.1:8489'}}}}
    if nested:
        config = {'Foreground': {'session': config}}
    assert not check(funnel=config)['ok']


def test_direct_funnel_api_and_disabled_funnel():
    assert not check(funnel={'AllowFunnel': {'host:8489': True}})['ok']
    assert check(funnel={'AllowFunnel': {'host:8489': False}})['ok']


def test_private_serve_and_public_outside_are_not_api_exposure():
    serve = {'Web': {'host:8489': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:8489'}}}}}
    assert check(serve=serve)['ok']
    outside = {'AllowFunnel': {'host:443': True},
               'Web': {'host:443': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:8767'}}}}}
    assert check(funnel=outside)['ok']


def test_forwarding_chain_and_cycles():
    config = {'AllowFunnel': {'host:443': True}, 'TCP': {
        '443': {'TCPForward': '127.0.0.1:9999'},
        '9999': {'TCPForward': '127.0.0.1:8489'},
        '8489': {'TCPForward': '127.0.0.1:443'}}}
    assert not check(serve=config)['ok']


@pytest.mark.parametrize('sockets', ['', 'unexpected output'])
def test_missing_or_malformed_socket_evidence_fails(sockets):
    with pytest.raises(ValueError):
        check(sockets)


def test_unknown_host_and_failed_tailscale_are_not_green():
    status = copy.deepcopy(STATUS)
    status['Self']['HostName'] = 'other'
    with pytest.raises(ValueError):
        check(status=status)
    status = {**STATUS, 'BackendState': 'Stopped'}
    with pytest.raises(ValueError):
        check(status=status)


@pytest.mark.parametrize('config', [{'NewForwarding': {}}, {'Services': {'svc:api': {'Tun': True}}},
    {'Web': {'host:443': {'Handlers': {'/': {'Proxy': 'unix:/api.sock'}}}}}])
def test_unrecognized_exposure_shapes_fail(config):
    with pytest.raises(ValueError):
        check(serve=config)
