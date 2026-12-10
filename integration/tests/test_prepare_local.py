import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'prepare_local.py'
spec = importlib.util.spec_from_file_location('prepare_local', SCRIPT)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class LocalManifestTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.backups = self.root / 'backups'
        self.output = self.root / 'output'
        for role in m.ROLES:
            package = 'guihua' if role == 'guihua' else 'zhizi'
            folder = self.backups / package / 'data/workspaces' / role
            folder.mkdir(parents=True)
            for name in ('SOUL.md', 'AGENTS.md', 'PROFILE.md'):
                (folder / name).write_text(f'{role}: {name}\n')

    def run_script(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), '--backups-dir', str(self.backups), '--output-dir', str(self.output), *args], capture_output=True, text=True)

    def authorize(self):
        return self.run_script('--deepseek-base-url', 'https://api.example.test/v1/', '--authorize-role-context')

    def test_requires_explicit_consent(self):
        self.assertNotEqual(self.run_script().returncode, 0)
        self.assertFalse((self.output / 'professional-prompts.json').exists())

    def test_generates_inventory_and_pins_all_role_files(self):
        result = self.authorize()
        self.assertEqual(result.returncode, 0, result.stderr)
        inventory = json.loads((self.output / 'backup-inventory.json').read_text())
        roles = json.loads((self.output / 'professional-prompts.json').read_text())
        self.assertEqual(len(inventory), 18)
        self.assertEqual(len(roles['files']), 18)
        self.assertEqual(roles['baseUrlSha256'], hashlib.sha256(b'https://api.example.test/v1').hexdigest())
        for row in roles['files']:
            self.assertEqual(row['sha256'], hashlib.sha256((self.backups / row['relative']).read_bytes()).hexdigest())
        before = (self.output / 'professional-prompts.json').read_bytes()
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual(before, (self.output / 'professional-prompts.json').read_bytes())

    def test_rejects_endpoint_with_credentials(self):
        for url in ('https://user:secret@example.test', 'https://example.test?key=secret'):
            self.assertNotEqual(self.run_script('--deepseek-base-url', url, '--authorize-role-context').returncode, 0)
        self.assertFalse((self.output / 'professional-prompts.json').exists())

    def test_rejects_symlink_outside_original_packages(self):
        secret = self.root / 'secret.txt'
        secret.write_text('must not be indexed')
        (self.backups / 'guihua/data/outside.txt').symlink_to(secret)
        self.assertNotEqual(self.authorize().returncode, 0)
        self.assertFalse((self.output / 'backup-inventory.json').exists())

    def test_missing_package_does_not_replace_existing_manifest(self):
        self.assertEqual(self.authorize().returncode, 0)
        path = self.output / 'backup-inventory.json'
        before = path.read_bytes()
        (self.backups / 'zhizi/data').rename(self.backups / 'zhizi/moved')
        self.assertNotEqual(self.run_script().returncode, 0)
        self.assertEqual(path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
