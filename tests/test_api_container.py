"""Offline packaging checks; Linux Docker runtime acceptance remains a release gate."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import re
import shlex
from types import SimpleNamespace

import pytest
from api import container


def context_includes(path, rules):
    """Match this repo's rooted Docker allowlist, including directory inheritance.

    Fail on syntax we don't implement instead of silently weakening the check.
    The real Linux build remains the authority for Docker's full pattern grammar.
    """
    included = True
    for line in rules.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        allow = line.startswith('!')
        pattern = line.removeprefix('!').strip('/')
        assert re.fullmatch(r'[A-Za-z0-9_./*\-]+', pattern), line
        regex = re.escape(pattern).replace(r'\*\*', '.*').replace(r'\*', '[^/]*')
        if re.fullmatch(regex + r'(?:/.*)?', path):
            included = allow
    return included


def test_every_copy_source_survives_dockerignore():
    root = Path(__file__).resolve().parents[1]
    rules = (root / '.dockerignore').read_text()
    tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=root).decode().split('\0')
    files = [p for p in tracked if p and (root / p).is_file()]
    for line in (root / 'Dockerfile').read_text().splitlines():
        if not line.startswith('COPY '):
            continue
        for source in shlex.split(line)[1:-1]:
            assert not source.startswith(('--', '[')), 'Extend test for new COPY syntax'
            if source.endswith('/'):
                matches = [p for p in files if p.startswith(source)]
            else:
                matches = [str(p.relative_to(root)) for p in root.glob(source) if p.is_file()]
            assert matches, f'COPY source has no files: {source}'
            assert all(context_includes(p, rules) for p in matches), f'Excluded COPY source: {source}'


def test_context_allowlist_requires_explicit_new_modules():
    rules = '**\n!inside/\ninside/**\n!inside/context.py\n'
    assert context_includes('inside/context.py', rules)
    assert not context_includes('inside/extensions.py', rules)
    assert not context_includes('inside/nested/context.py', rules)


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    source, destination = tmp_path / 'source', tmp_path / 'runtime'
    source.mkdir(mode=0o700)
    destination.mkdir(mode=0o700)
    for name in container.FILES:
        (source / name).write_bytes(b'private fixture')
        (source / name).chmod(0o600)
    original = Path.lstat
    def root_owned(path):
        info = original(path)
        return SimpleNamespace(st_mode=info.st_mode, st_uid=0)
    monkeypatch.setattr(Path, 'lstat', root_owned)
    calls = []
    monkeypatch.setattr(os, 'chown', lambda *args: calls.append(args))
    return source, destination, calls


def test_private_inputs_copied_before_directory_ownership_changes(inputs):
    source, destination, calls = inputs
    container.prepare(source, destination, 999, 999)
    assert calls[-1] == (destination, 999, 999)
    assert len(calls) == len(container.FILES) + 1
    for name in container.FILES:
        assert (destination / name).read_bytes() == b'private fixture'
        assert (destination / name).stat().st_mode & 0o777 == 0o400
        assert (source / name).stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize('bad', ['directory', 'file', 'symlink', 'root_uid'])
def test_unsafe_inputs_stop_before_serving(inputs, bad):
    source, destination, _ = inputs
    uid = 999
    if bad == 'directory':
        source.chmod(0o755)
    elif bad == 'file':
        (source / 'config.json').chmod(0o644)
    elif bad == 'symlink':
        (source / 'config.json').unlink()
        (source / 'config.json').symlink_to(source / 'installation.json')
    else:
        uid = 0
    with pytest.raises(ValueError):
        container.prepare(source, destination, uid, 999)


def test_entrypoint_drops_identity_before_exec(monkeypatch):
    sequence = []
    monkeypatch.setenv('ZAUM_API_UID', '999')
    monkeypatch.setenv('ZAUM_API_GID', '998')
    monkeypatch.setenv('ZAUM_API_CONFIG', 'before')
    monkeypatch.setenv('CREDENTIALS_DIRECTORY', 'before')
    monkeypatch.setattr(container, 'prepare', lambda *a: sequence.append('copy'))
    monkeypatch.setattr(os, 'setgroups', lambda groups: sequence.append(('groups', groups)))
    monkeypatch.setattr(os, 'setgid', lambda gid: sequence.append(('gid', gid)))
    monkeypatch.setattr(os, 'setuid', lambda uid: sequence.append(('uid', uid)))
    monkeypatch.setattr(os, 'execv', lambda exe, args: sequence.append(('exec', args)))
    container.main()
    assert sequence[:4] == ['copy', ('groups', []), ('gid', 998), ('uid', 999)]
    assert '--no-proxy-headers' in sequence[-1][1]
    assert sequence[-1][1][sequence[-1][1].index('--host') + 1] == '0.0.0.0'


def test_image_source_closure_imports_without_checkout_or_config(tmp_path):
    # Match Docker's code-only allowlist, excluding all runtime JSON and credentials.
    for directory in ('api', 'apis', 'client', 'rehearsal', 'history', 'inside', 'identity', 'lifecycle', 'witness'):
        for path in Path(directory).rglob('*.py'):
            if directory == 'apis' and path.parent not in (Path('apis'), Path('apis/model'), Path('apis/being'), Path('apis/memory')):
                continue
            if directory == 'apis' and path.parent == Path('apis') and path.name not in ('__init__.py', 'refusals.py'):
                continue
            if directory == 'lifecycle' and path.name not in ('__init__.py', 'tool_grants.py'):
                continue
            target = tmp_path / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    for name in ('work_stops.py', 'model_limits.py', 'funding.py', 'context_composition.py', 'agent_context.py', 'runtime_config.py', 'context_window.py', 'dialogue.py', 'dialogue_store.py', 'request_funding.py'):
        shutil.copyfile(name, tmp_path / name)
    result = subprocess.run([sys.executable, '-c', 'import api.app; import api.container; import inside.context'], cwd=tmp_path,
                            env={k: v for k, v in os.environ.items() if k != 'PYTHONPATH'}, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert not list(tmp_path.rglob('*.json'))
