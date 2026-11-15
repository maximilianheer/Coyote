"""Device-free regressions for the proposed root-owned read-only helper."""
import importlib.machinery
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class InspectorTests(unittest.TestCase):
    def setUp(self):
        helper = Path(__file__).parent / 'helpers/coyote-bench-process-inspect'
        loader = importlib.machinery.SourceFileLoader('inspector', str(helper))
        self.module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(self.module)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.process = Path(self.temp.name) / '123'
        self.process.mkdir()
        (self.process / 'stat').write_text('123 (example process) S 1 2 3')
        (self.process / 'environ').write_bytes(b'EXAMPLE=value\0')
        (self.process / 'fd').mkdir()
        (self.process / 'maps').write_text('')
        self.uid = self.process.stat().st_uid
        self.token = 'a' * 32

    def inspect(self):
        with patch.object(self.module.Path, 'glob', return_value=[self.process]):
            return self.module.inspect(self.token, self.uid)

    def test_clean_process_passes(self):
        self.assertEqual(self.inspect(), [123])

    def test_original_owner_blocks(self):
        (self.process / 'environ').write_bytes(('COYOTE_BENCH_OWNER=' + self.token).encode())
        with self.assertRaisesRegex(RuntimeError, 'Original reservation'):
            self.inspect()

    def test_device_descriptor_blocks(self):
        (self.process / 'fd/4').symlink_to('/dev/coyote_fpga_0_v0')
        with self.assertRaisesRegex(RuntimeError, 'holds a Coyote'):
            self.inspect()

    def test_mapping_without_descriptor_blocks(self):
        (self.process / 'maps').write_text('0000-ffff rw /dev/coyote_fpga_0_v0')
        with self.assertRaisesRegex(RuntimeError, 'mapping'):
            self.inspect()

    def test_permission_error_is_not_clean(self):
        with patch.object(self.module.Path, 'read_bytes', side_effect=PermissionError()):
            with self.assertRaises(PermissionError):
                self.inspect()

    def test_token_is_not_an_arbitrary_path_or_command(self):
        for arguments in [[], ['/tmp/request.json'], ['a' * 32, '/tmp/script'], ['a;id']]:
            with self.assertRaises(ValueError):
                self.module.main(arguments)

    def test_requires_root_and_exact_host(self):
        with patch.object(self.module.os, 'geteuid', return_value=1000):
            with self.assertRaises(PermissionError):
                self.module.main([self.token])
        with patch.object(self.module.os, 'geteuid', return_value=0), \
                patch.object(self.module.socket, 'gethostname', return_value='build-host'):
            with self.assertRaisesRegex(RuntimeError, 'Wrong benchmark host'):
                self.module.main([self.token])


if __name__ == '__main__':
    unittest.main()
