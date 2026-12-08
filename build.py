"""Bundle the plugin from its listed local sources. No real vault or config is opened."""
import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def build(out):
    out.mkdir(parents=True, exist_ok=False)
    for subpath in (
        'product/manifest.json', 'product/writer.py', 'product/history.py', 'product/project.py',
        'lab-01/revisions.py', 'lab-02/journal.py', 'research-05/knowledge.py', 'lab-04b/styles.css',
    ):
        shutil.copyfile(ROOT / subpath, out / Path(subpath).name)
    text = (ROOT/'product/main.cjs').read_text(encoding='utf-8')
    panel = (ROOT/'lab-04/panel.cjs').read_text(encoding='utf-8')
    def replace(needle, value):
        nonlocal text
        if text.count(needle) != 1:
            raise ValueError('Unexpected host source layout')
        text = text.replace(needle, value)
    replace("const {compareText} = require('./compare.cjs');", panel[:panel.index('function mountPanel')])
    for function, filename in [('Recorder','runtime'),('mountProject','project-ui')]:
        needle = "const {"+function+"} = require('./"+filename+".cjs');"
        module = (ROOT / f'product/{filename}.cjs').read_text(encoding='utf-8')
        replace(needle, "const {"+function+"} = (() => { const module = {};\n"+module+"\nreturn module.exports; })();")
    (out/'main.js').write_text(text, encoding='utf-8')

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path, help='New directory; never use an active vault')
    build(parser.parse_args().output)
