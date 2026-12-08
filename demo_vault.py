"""Create a NEW synthetic test vault. Never install into an existing directory."""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import build

def create(root):
    root = root.absolute()
    root.mkdir(mode=0o700, exist_ok=False)
    plugin = root/'.obsidian/plugins/pale-revisions'
    build(plugin)
    (plugin/'installation.json').write_text(json.dumps({
        'vault': str(root.resolve()), 'python': str(Path(sys.executable).absolute()),
        'strict': ['Example.md']
    }), encoding='utf-8')
    (root/'.obsidian/community-plugins.json').write_text('["pale-revisions"]\n', encoding='utf-8')
    (root/'Example.md').write_text('A synthetic sentence for editing.\n', encoding='utf-8')

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('new_directory',type=Path)
    create(parser.parse_args().new_directory)
