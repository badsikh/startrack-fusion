import hashlib
import json
from pathlib import Path
import unittest

REPO=Path(__file__).resolve().parents[2]

class BundleTest(unittest.TestCase):
    def test_resource_manifest_matches_shipped_files(self):
        base=REPO/'resources/health/workspaces'
        rows=json.loads((REPO/'resources/health/SOURCES.json').read_text())
        self.assertGreater(len(rows),60)
        self.assertEqual({r['path'] for r in rows},{str(p.relative_to(base)) for p in base.rglob('*') if p.is_file() and '__pycache__' not in p.parts})
        for row in rows:
            path=base/row['path']
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),row['sha256'],row['path'])
            self.assertNotIn(path.suffix,{'.db','.sqlite','.zip'})
            self.assertNotIn('sessions',path.parts)

    def test_six_public_roles_have_three_context_files(self):
        roles=list((REPO/'resources/roles').iterdir())
        self.assertEqual(len(roles),6)
        for role in roles:
            self.assertEqual({p.name for p in role.iterdir()},{'AGENTS.md','SOUL.md','PROFILE.md'})

    def test_credentials_are_not_in_configuration_example(self):
        lines=(REPO/'.env.example').read_text().splitlines()
        self.assertIn('DEEPSEEK_API_KEY=',lines)
        self.assertIn('WORKBENCH_PASSWORD=',lines)

if __name__=='__main__':unittest.main()
