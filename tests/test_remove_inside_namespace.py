"""Namespace edits retain Tuwunel's access to its registration and its backup."""
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('remove_inside_namespace',
    REPO / 'deploy/child-process/remove_inside_namespace.py')
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


class RegistrationMetadataTest(unittest.TestCase):
    def fixture(self, folder, mode):
        path = Path(folder) / 'zaum-pair.yaml'
        document = {'id':'zaum-pair', 'as_token':'fixture-as', 'hs_token':'fixture-hs',
            'namespaces':{'users':[{'regex':'^@zaum-'+side+'-[a-z][a-z0-9_]*:'+re.escape('zaum.ai')+'$',
                                   'exclusive':True} for side in ('outside','inside')],
                          'aliases':[{'regex':'fixture-alias','exclusive':True}]}}
        path.write_text(json.dumps(document))
        path.chmod(mode)
        return path, document

    def test_preserves_original_metadata_on_replacement_and_backup(self):
        for mode in (0o600, 0o640):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                path, old = self.fixture(folder, mode)
                info = SimpleNamespace(st_uid=0, st_gid=123, st_mode=stat.S_IFREG | mode)
                with patch.object(Path, 'lstat', return_value=info), patch.object(script.os, 'fchown') as chown:
                    script.update(path, 'zaum.ai')
                self.assertEqual([call.args[1:] for call in chown.call_args_list], [(0,123), (0,123)])
                [backup] = path.parent.glob('*.before-child-process-*')
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)
                self.assertEqual(stat.S_IMODE(backup.stat().st_mode), mode)
                self.assertEqual(json.loads(backup.read_text()), old)
                wanted = {**old, 'namespaces':{**old['namespaces'], 'users':old['namespaces']['users'][:1]}}
                self.assertEqual(json.loads(path.read_text()), wanted)
                inode = path.stat().st_ino
                with patch.object(Path, 'lstat', return_value=info):
                    script.update(path, 'zaum.ai')
                self.assertEqual(path.stat().st_ino, inode)

    def test_unsafe_registration_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            path, old = self.fixture(folder, 0o640)
            for uid, mode in ((1, stat.S_IFREG | 0o640), (0, stat.S_IFREG | 0o660),
                              (0, stat.S_IFREG | 0o644), (0, stat.S_IFLNK | 0o600)):
                with patch.object(Path, 'lstat', return_value=SimpleNamespace(st_uid=uid, st_gid=123, st_mode=mode)):
                    with self.assertRaises(ValueError):
                        script.update(path, 'zaum.ai')
            self.assertEqual(json.loads(path.read_text()), old)
            self.assertEqual(list(path.parent.iterdir()), [path])

    @unittest.skipUnless(os.geteuid() == 0, 'real ownership check runs in disposable root container')
    def test_real_root_ownership_and_service_group_survive(self):
        with tempfile.TemporaryDirectory() as folder:
            path, _ = self.fixture(folder, 0o640)
            os.chown(path, 0, 123)
            script.update(path, 'zaum.ai')
            [backup] = path.parent.glob('*.before-child-process-*')
            for candidate in (path, backup):
                info = candidate.stat()
                self.assertEqual((info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)), (0,123,0o640))


if __name__ == '__main__':
    unittest.main()
