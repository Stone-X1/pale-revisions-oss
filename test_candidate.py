"""Local-only synthetic checks. No network, no Obsidian launch, no personal files."""
import json
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from build import build
from demo_vault import create

class BundleTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp=Path(tmp.name)
    def test_existing_destination_untouched(self):
        marker=self.tmp/'marker'
        marker.write_text('unchanged',encoding='utf-8')
        with self.assertRaises(FileExistsError): create(self.tmp)
        self.assertEqual(list(self.tmp.iterdir()),[marker])
        self.assertEqual(marker.read_text(encoding='utf-8'),'unchanged')
    def test_demo_host_configuration(self):
        vault=self.tmp/'demo'
        create(vault)
        cfg=json.loads((vault/'.obsidian/plugins/pale-revisions/installation.json').read_text())
        self.assertEqual(cfg['vault'],str(vault.resolve()))
        self.assertEqual(cfg['strict'],['Example.md'])
        self.assertTrue(Path(cfg['python']).is_file())
        self.assertEqual(json.loads((vault/'.obsidian/community-plugins.json').read_text()),['pale-revisions'])
    def test_build_reproducible_and_parsable(self):
        a,b=self.tmp/'A',self.tmp/'B'
        build(a);build(b)
        snapshot=lambda folder:{p.name:p.read_bytes() for p in folder.iterdir()}
        self.assertEqual(snapshot(a),snapshot(b))
        subprocess.run(['node','--check',str(a/'main.js')],check=True)
    def test_built_entry_loads_with_host_stubs(self):
        bundle = self.tmp / 'bundle'
        build(bundle)
        probe = Path(__file__).resolve().parent / 'tests' / 'load-bundle.cjs'
        subprocess.run(['node', str(probe), str(bundle / 'main.js')], check=True)
    def test_built_writer_retains_two_versions(self):
        bundle=self.tmp/'bundle'
        build(bundle);sys.path.insert(0,str(bundle))
        self.addCleanup(sys.path.remove,str(bundle))
        from writer import Writer
        w=Writer(self.tmp/'scratch',uuid.uuid4().hex)
        self.addCleanup(w.journal.close)
        texts=('A first sentence.\n','A revised sentence.\n')
        seqs=[w.request(dict(op='sample',id=uuid.uuid4().hex,path='Example.md',text=t)) for t in texts]
        stream=w.request({'op':'list'})[0]['stream']
        for seq,t in zip(seqs,texts):
            self.assertEqual(w.request(dict(op='read',stream=stream,seq=seq)),t)
if __name__=='__main__':unittest.main(verbosity=2)
