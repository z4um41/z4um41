"""Acceptance must reject a different outside or an HTTP failure without retry."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

import pytest
from tools.e2e import outside_api

SETTINGS = json.loads(Path('deploy/spire/settings.json').read_text())
IDENTITY = {'kind':'outside', 'issuer':SETTINGS['issuer'],
            'subject':SETTINGS['workloads']['e2e_inside']['subject'], 'being':'e2e_inside'}


@pytest.mark.parametrize('status,identity', [(200, IDENTITY), (200, {**IDENTITY, 'being':'prime'}), (503, {}), (302, {})])
def test_acceptance_checks_api_identity_and_never_retries(monkeypatch, capsys, status, identity):
    seen = []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            assert self.headers['Authorization'] == 'SPIFFE private-fixture-token'
            self.send_response(status)
            if status == 302:
                self.send_header('Location', '/redirected')
            self.end_headers()
            self.wfile.write(json.dumps(identity).encode())
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    monkeypatch.setattr(outside_api, 'fetch', lambda *args: ('private-fixture-token', {'expires_at':123}))
    try:
        origin = 'http://127.0.0.1:' + str(server.server_port)
        if status == 200 and identity == IDENTITY:
            outside_api.prove(Path('/unused'), SETTINGS, origin)
            assert json.loads(capsys.readouterr().out)['outside_api_identity'] == IDENTITY
        else:
            with pytest.raises((RuntimeError, ValueError)):
                outside_api.prove(Path('/unused'), SETTINGS, origin)
            assert capsys.readouterr().out == ''
        assert seen == ['/v1/identity']
    finally:
        server.shutdown(); thread.join(); server.server_close()
