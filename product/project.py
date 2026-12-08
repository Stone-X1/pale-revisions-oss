"""Git-owned project snapshots, writing worktrees, and selective review previews."""
import json
import re
import sqlite3
import subprocess
import tempfile
import time
import uuid
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from journal import sha, validate_text
from knowledge import Graph
from revisions import GitHistory, excluded, git_environment, safe_path, scan


def valid_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value):
        raise ValueError('操作 ID 无效')
    return value


def checked_path(path):
    safe_path(path)
    if any(excluded(part) for part in path.split('/')):
        raise ValueError('路径在快照范围之外')
    return path


class Project:
    def __init__(self, writer, vault):
        self.writer = writer
        self.db = writer.db
        self.vault = Path(vault).resolve(strict=True)
        self.state = writer.journal.state
        repo = self.state / 'project.git'
        self.git = GitHistory(repo, create=not (repo / 'HEAD').is_file())
        self.draft_root = self.vault.with_name(self.vault.name + '-drafts')
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS checkpoints (
                id TEXT PRIMARY KEY, commit_id TEXT NOT NULL, name TEXT NOT NULL,
                created INTEGER NOT NULL, published INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS drafts (
                id TEXT PRIMARY KEY, checkpoint TEXT NOT NULL, name TEXT NOT NULL, base TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS reviews (
                id TEXT PRIMARY KEY, draft TEXT NOT NULL, proposal TEXT NOT NULL, path TEXT NOT NULL,
                before TEXT, after TEXT NOT NULL, commit_id TEXT NOT NULL,
                selection TEXT NOT NULL, adopted INTEGER NOT NULL DEFAULT 0
            );
        """)
        for op, commit in list(self.db.execute('SELECT id,commit_id FROM checkpoints WHERE published=0')):
            self.publish(op, commit)
        for key, commit in list(self.db.execute('SELECT id,commit_id FROM reviews WHERE adopted=0')):
            if self.ref('refs/pale/reviews/' + key) == commit:
                self.adopted(key)

    def ref(self, name):
        value = self.git.git('rev-parse', '--verify', name, allow=True)
        return value.decode().strip() if value else None

    def create_ref(self, name, commit):
        old = self.ref(name)
        if old is None:
            self.git.git('update-ref', name, commit, '0' * len(commit))
        elif old != commit:
            raise ValueError('Git 引用与已登记操作不一致')

    def publish(self, operation, commit):
        name = 'refs/pale/checkpoints/' + operation
        if self.manifest(commit)['operation'] != operation:
            raise ValueError('快照清单与操作 ID 不一致')
        self.create_ref(name, commit)
        with self.db:
            self.db.execute('UPDATE checkpoints SET published=1 WHERE id=?', (operation,))
        return commit

    def manifest(self, commit):
        return json.loads(self.git.git('show', commit + ':manifest.json'))

    def checkpoint(self, request):
        operation = valid_id(request['id'])
        prior = self.db.execute('SELECT commit_id FROM checkpoints WHERE id=?', (operation,)).fetchone()
        if prior:
            return self.publish(operation, prior[0])
        label = request['name'].strip()[:120]
        if not label:
            raise ValueError('请输入快照名称')
        files = scan(self.vault)
        tree = self.git.build_tree(files)
        blobs = {}
        for row in self.git.git('ls-tree', '-r', '-z', tree).split(b'\0'):
            if row:
                meta, file = row.split(b'\t', 1)
                blobs[file.decode()] = meta.split()[2].decode()
        entries = []
        refs = []
        known = dict(self.db.execute('SELECT path,id FROM notes WHERE deleted IS NULL'))
        new_notes = []
        for path, (_, mode) in sorted(files.items()):
            checked_path(path)
            note = known.get(path)
            tracks = []
            if path.lower().endswith('.md'):
                if not note:
                    note = uuid.uuid4().hex
                    new_notes.append((note, path))
                for stream, seq in self.db.execute("""
                    SELECT s.id,h.seq FROM streams s JOIN heads h ON h.doc=s.id WHERE s.note=? ORDER BY s.id
                """, (note,)):
                    ref = self.writer.history.reference(stream, seq)
                    self.writer.journal.recover(stream, seq)
                    tracks.append(ref)
                    refs.append((operation, stream, seq))
            entries.append(dict(path=path, note=note, blob=blobs[path], mode=mode, tracks=tracks,
                                observation=None if tracks else '暂无已确认的编辑器或采样版本'))
        previous = self.db.execute("""
            SELECT commit_id FROM checkpoints WHERE published=1 ORDER BY rowid DESC LIMIT 1
        """).fetchone()
        manifest = dict(format=1, archive=self.writer.history.archive, operation=operation, name=label, files=entries)
        oid = self.git.git('hash-object', '-w', '--stdin',
                           data=json.dumps(manifest, ensure_ascii=False).encode()).strip()
        root = self.git.git('mktree', data=b'100644 blob ' + oid + b'\tmanifest.json\n040000 tree '
                            + tree.encode() + b'\tworkspace\n').decode().strip()
        parent = ['-p', previous[0]] if previous else []
        commit = self.git.git('commit-tree', root, *parent, '-m', label).decode().strip()
        with self.db:
            self.db.executemany('INSERT INTO notes VALUES (?, ?, NULL)', new_notes)
            self.db.executemany('INSERT INTO protected_versions VALUES (?, ?, ?)', refs)
            self.db.execute('INSERT INTO checkpoints VALUES (?, ?, ?, ?, 0)',
                            (operation, commit, label, time.time_ns()))
        return self.publish(operation, commit)

    def checkpoints(self):
        return [dict(id=key, commit=commit, name=name, time_ns=created)
                for key, commit, name, created in self.db.execute(
                    'SELECT id,commit_id,name,created FROM checkpoints WHERE published=1 ORDER BY rowid DESC')]

    def checkpoint_commit(self, key):
        row = self.db.execute('SELECT commit_id FROM checkpoints WHERE id=? AND published=1', (valid_id(key),)).fetchone()
        if not row or self.ref('refs/pale/checkpoints/' + key) != row[0]:
            raise ValueError('快照不存在或 Git 引用不可用')
        return row[0]

    def graph(self, key):
        commit = self.checkpoint_commit(key)
        files = self.manifest(commit)['files']
        entries = {f['note']: SimpleNamespace(path=f['path'], draft=None, disk=f['blob'])
                   for f in files if f['note'] and f['path'].lower().endswith('.md')}
        store = SimpleNamespace(state=lambda _: entries,
                                content=lambda oid: self.git.git('cat-file', 'blob', oid).decode(errors='replace'))
        graph = Graph(store, commit).build()
        paths = {node['doc']: node['path'] for node in graph['nodes']}
        return [dict(edge, source=paths[edge['source']], target=paths.get(edge['target']),
                     candidates=[paths[candidate] for candidate in edge['candidates']]) for edge in graph['edges']]

    def make_draft(self, request):
        key = valid_id(request['id'])
        existing = self.db.execute('SELECT checkpoint,name,base FROM drafts WHERE id=?', (key,)).fetchone()
        if existing:
            checkpoint, label, base = existing
        else:
            checkpoint, label = request['checkpoint'], request['name'].strip()[:120]
            if not label:
                raise ValueError('请输入草案名称')
            commit = self.checkpoint_commit(checkpoint)
            tree = self.git.git('rev-parse', commit + ':workspace').decode().strip()
            base = self.git.git('commit-tree', tree, '-p', commit, '-m', 'Draft: ' + label).decode().strip()
            with self.db:
                self.db.execute('INSERT INTO drafts VALUES (?,?,?,?)', (key, checkpoint, label, base))
        self.create_ref('refs/pale/draft-base/' + key, base)
        path = self.draft_root / key
        self.draft_root.mkdir(mode=0o700, exist_ok=True)
        if self.draft_root.is_symlink() or path.is_symlink():
            raise ValueError('草案路径不是独立目录')
        if not path.exists():
            branch = 'pale-draft/' + key
            if self.ref('refs/heads/' + branch) is None:
                self.git.git('branch', branch, base)
            self.git.git('worktree', 'add', str(path), branch)
        self.draft_path(key)
        return dict(id=key, checkpoint=checkpoint, name=label, base=base, path=str(path))

    def draft_path(self, key):
        target = self.draft_root / valid_id(key)
        paths = self.git.git('worktree', 'list', '--porcelain', '-z').split(b'\0')
        own = b'worktree ' + str(target).encode()
        if target.resolve() != target or own not in paths:
            raise ValueError('草案工作目录不可用')
        return target

    def drafts(self):
        out = []
        for key, checkpoint, name, base in self.db.execute('SELECT * FROM drafts ORDER BY rowid DESC'):
            path = self.draft_root / key
            out.append(dict(id=key, checkpoint=checkpoint, name=name, base=base,
                            path=str(path), available=path.is_dir()))
        return out

    def proposal(self, request):
        key, op = valid_id(request['draft']), valid_id(request['id'])
        ref = f'refs/pale/proposals/{key}/{op}'
        commit = self.ref(ref)
        if not commit:
            base = self.db.execute('SELECT base FROM drafts WHERE id=?', (key,)).fetchone()
            if not base:
                raise ValueError('草案不存在')
            tree = self.git.build_tree(scan(self.draft_path(key)))
            commit = self.git.git('commit-tree', tree, '-p', base[0], '-m', 'Review proposal').decode().strip()
            self.create_ref(ref, commit)
        return dict(id=op, **self.changes(key, op))

    def changes(self, key, op):
        draft = self.db.execute('SELECT base FROM drafts WHERE id=?', (valid_id(key),)).fetchone()
        proposal = self.ref(f'refs/pale/proposals/{key}/{valid_id(op)}')
        if not draft or not proposal:
            raise ValueError('草案提案不可用')
        raw = self.git.git('diff', '--name-status', '--no-renames', '-z', draft[0], proposal).split(b'\0')
        rows = [dict(kind=kind.decode(), path=path.decode()) for kind, path in zip(raw[0:-1:2], raw[1:-1:2])]
        return dict(commit=proposal, base=draft[0], rows=rows)

    def proposals(self, key):
        valid_id(key)
        lines = self.git.git('for-each-ref', '--sort=-creatordate',
                             '--format=%(refname) %(creatordate:unix)', 'refs/pale/proposals/' + key).decode().splitlines()
        return [dict(id=ref.rsplit('/', 1)[-1], time=int(created))
                for ref, created in (line.split() for line in lines)]

    def review_history(self, key):
        rows = self.db.execute("""
            SELECT id,proposal,path,selection,adopted FROM reviews WHERE draft=? ORDER BY rowid DESC
        """, (valid_id(key),))
        return [dict(id=operation, proposal=proposal, path=path, selection=json.loads(selection), adopted=bool(adopted))
                for operation, proposal, path, selection, adopted in rows]

    def file_change(self, r):
        change = self.changes(r['draft'], r['proposal'])
        path = checked_path(r['path'])
        if not path.lower().endswith('.md') or not any(row['path'] == path for row in change['rows']):
            raise ValueError('请选择有变更的 Markdown')
        original = self.read(change['base'], path)
        incoming = self.read(change['commit'], path)
        if r.get('editor'):
            original = self.editor_text(original)
            incoming = self.editor_text(incoming)
        return change, original, incoming

    @staticmethod
    def editor_text(text):
        return None if text is None else text.replace('\r\n', '\n').replace('\r', '\n')

    @staticmethod
    def hunks(original, incoming):
        if original is None or incoming is None:
            return []
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in [('base', original), ('incoming', incoming)]:
                (Path(tmp) / name).write_bytes(text.encode())
            command = subprocess.run(
                ['git', 'diff', '--no-index', '--no-color', '--no-ext-diff', '--text', '-U0', '--', 'base', 'incoming'],
                cwd=tmp, capture_output=True, timeout=15, env=git_environment())
            if command.returncode not in (0, 1):
                raise ValueError('无法生成提案差异')
        parts = re.split(r'(?m)(?=^@@ -)', command.stdout.decode())[1:]
        return parts

    def review_hunks(self, r):
        _, original, incoming = self.file_change(r)
        return self.hunks(original, incoming)

    def selected_text(self, original, incoming, selection):
        if selection is None:
            return incoming
        hunks = self.hunks(original, incoming)
        if not isinstance(selection, list) or not selection or any(
            type(index) is not int or not 0 <= index < len(hunks) for index in selection
        ) or sorted(set(selection)) != selection:
            raise ValueError('请选择有效的段落')
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'text.md'
            file.write_bytes(original.encode())
            patch = ('--- a/text.md\n+++ b/text.md\n' + ''.join(hunks[index] for index in selection)).encode()
            command = subprocess.run(['git', 'apply', '--unidiff-zero', '--whitespace=nowarn', '-'], cwd=tmp, input=patch,
                                     capture_output=True, timeout=15, env=git_environment())
            if command.returncode:
                raise ValueError('所选段落无法应用到草案基线')
            return file.read_bytes().decode()

    def read(self, commit, path):
        checked_path(path)
        blob = self.git.git('show', commit + ':' + path, allow=True)
        return None if blob is None else blob.decode('utf-8')

    def preview(self, r):
        _, original, incoming = self.file_change(r)
        incoming = self.selected_text(original, incoming, r.get('selection'))
        current = r['current']
        if incoming is None:
            return dict(conflict='草案删除了该笔记，可在主稿中另行处理。', before=current)
        if current == original or current == incoming:
            return dict(before=current, after=incoming)
        if original is None or current is None:
            return dict(conflict='主稿与草案对文件的新建或删除存在冲突。', before=current)
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / name for name in ('current', 'base', 'draft')]
            for file, text in zip(paths, (current, original, incoming)):
                file.write_bytes(text.encode())
            result = subprocess.run(['git', 'merge-file', '-p', *map(str, paths)], capture_output=True, timeout=15, env=git_environment())
        if result.returncode != 0:
            return dict(conflict='主稿与草案修改了重叠区域。请在草案里解决冲突并重新预览。', before=current)
        return dict(before=current, after=result.stdout.decode())

    def prepare_review(self, r):
        key = valid_id(r['id'])
        result = self.preview(r)
        if 'conflict' in result or result['after'] != r['expected']:
            raise ValueError('审核内容已变化，请重新预览')
        selection = json.dumps(r.get('selection'))
        before = sha(result['before'].encode()) if result['before'] is not None else None
        after = validate_text(result['after'])
        digest = sha(after)
        data = (r['draft'], r['proposal'], r['path'], before, digest, selection)
        previous = self.db.execute("""
            SELECT draft,proposal,path,before,after,selection,commit_id FROM reviews WHERE id=?
        """, (key,)).fetchone()
        if previous:
            if previous[:-1] != data:
                raise ValueError('审核操作 ID 已被使用')
            self.create_ref('refs/pale/review-previews/' + key, previous[-1])
            return dict(id=key)
        source = self.changes(r['draft'], r['proposal'])
        record = dict(format=1, operation=key, draft=r['draft'], proposal=source['commit'],
                      base=source['base'], path=r['path'], before=before, after=digest,
                      selection=r.get('selection'))
        tree = self.git.build_tree({'workspace/' + r['path']: (after, '100644'),
                                    'review.json': (json.dumps(record, ensure_ascii=False).encode(), '100644')})
        # The selected result is its own Git object. The proposal remains an
        # independent object, so dropped files/hunks do not count as merged.
        commit = self.git.git('commit-tree', tree, '-m', 'Selective review result').decode().strip()
        with self.db:
            self.db.execute("""
                INSERT INTO reviews (id,draft,proposal,path,before,after,selection,commit_id)
                VALUES (?,?,?,?,?,?,?,?)
            """, (key, *data, commit))
        self.create_ref('refs/pale/review-previews/' + key, commit)
        return dict(id=key)

    def adopted(self, key):
        row = self.db.execute('SELECT commit_id FROM reviews WHERE id=?', (valid_id(key),)).fetchone()
        if not row:
            raise ValueError('审核记录不可用')
        self.create_ref('refs/pale/reviews/' + key, row[0])
        with self.db:
            self.db.execute('UPDATE reviews SET adopted=1 WHERE id=?', (key,))

    def backup(self, r):
        key = valid_id(r['id'])
        commit = self.checkpoint(dict(id=key, name='独立备份'))
        destination = self.vault.with_name(self.vault.name + '-backup-' + key)
        if destination.exists():
            info = json.loads((destination / 'backup.json').read_text(encoding='utf-8'))
            if info.get('commit') != commit:
                raise ValueError('备份目标已存在')
            return str(destination)
        with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
            location = Path(temp) / 'backup'
            location.mkdir(mode=0o700)
            bundle = location / 'project.bundle'
            self.git.git('bundle', 'create', str(bundle), '--all')
            with closing(sqlite3.connect(location / 'journal.sqlite3')) as copy:
                self.db.backup(copy)
                copy.execute('UPDATE runs SET closed=? WHERE id=?', (time.time_ns(), self.writer.run))
                copy.commit()
                if copy.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise ValueError('备份 SQLite 校验失败')
            install_config = self.state.parent / 'installation.json'
            if install_config.is_file():
                policy = json.loads(install_config.read_text(encoding='utf-8')).get('strict', [])
                (location / 'policy.json').write_text(json.dumps({'strict': policy}), encoding='utf-8')
            (location / 'backup.json').write_text(json.dumps(dict(format=1, checkpoint=key, commit=commit)),
                                                 encoding='utf-8')
            location.rename(destination)
        return str(destination)
