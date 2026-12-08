"""One stdio writer per test Vault. Durable acknowledgements use Lab 02."""
import json
import sys
import time
import uuid

from journal import Journal, apply_utf16, sha, validate_text
from history import History


class Writer:
    def __init__(self, directory, run, vault=None):
        self.journal = Journal(directory)
        self.db = self.journal.db
        self.run = run
        self.vault = vault
        self.project = None
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, opened INTEGER NOT NULL, closed INTEGER
            );
            CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY, path TEXT, deleted INTEGER);
            CREATE UNIQUE INDEX IF NOT EXISTS live_path ON notes(path) WHERE deleted IS NULL;
            CREATE TABLE IF NOT EXISTS streams (
                id TEXT PRIMARY KEY, note TEXT NOT NULL, reason TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS operations (id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS gaps (
                id TEXT PRIMARY KEY, run TEXT NOT NULL, time INTEGER NOT NULL, reason TEXT NOT NULL
            );
        """)
        self.history = History(self)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO runs VALUES (?, ?, NULL)", (run, time.time_ns()))

        if self.vault and self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='checkpoints'"
        ).fetchone() and self.db.execute("SELECT 1 FROM checkpoints WHERE published=0 LIMIT 1").fetchone():
            try:
                self.open_project()
            except (ValueError, OSError, RuntimeError):
                # The project panel can retry or display its Git error while
                # the independent document history stays available.
                pass

    def open_project(self):
        if self.project is None:
            if not self.vault:
                raise ValueError('项目工作目录不可用')
            from project import Project
            self.project = Project(self, self.vault)
        return self.project

    def capture(self, r):
        stream, start = r['stream'], r['start']
        packets = r['packets']
        existing = self.db.execute("SELECT note FROM streams WHERE id=?", (stream,)).fetchone()
        note = None
        if start == 1 and not existing:
            row = self.db.execute("SELECT id FROM notes WHERE path=? AND deleted IS NULL", (r['path'],)).fetchone()
            note = row[0] if row else uuid.uuid4().hex
        elif not existing:
            raise ValueError('Unknown history stream')

        # Lab 02 needs each staged predecessor's digest. Derive it in the writer,
        # including on a retry where the durable head may already have advanced.
        previous = None
        if start > 1:
            head = self.db.execute("SELECT seq FROM heads WHERE doc=?", (stream,)).fetchone()
            if head and head[0] == start - 1 and stream in self.journal.cache:
                previous = self.journal.cache[stream]
            else:
                previous = self.journal.recover(stream, start - 1)

        events = []
        for seq, packet in enumerate(packets, start):
            base = sha(previous) if previous is not None else None
            previous = validate_text(packet['text']) if 'text' in packet else apply_utf16(previous, packet['changes'])
            events.append(dict(doc=stream, seq=seq, event=f'{stream}:{seq}', base=base,
                               source='editor-draft', **packet))

        def register(db):
            if note:
                db.execute("INSERT OR IGNORE INTO notes VALUES (?, ?, NULL)", (note, r['path']))
                db.execute("INSERT INTO streams VALUES (?, ?, ?)", (stream, note, r['reason']))

        self.journal.batch(events, finalize=register if note else None)
        while len(self.journal.cache) > 32:
            self.journal.cache.pop(next(iter(self.journal.cache)))
        return start + len(events) - 1

    def metadata(self, r):
        with self.db:
            if not self.db.execute("INSERT OR IGNORE INTO operations VALUES (?)", (r['id'],)).rowcount:
                return
            if r['op'] == 'gap':
                self.db.execute("INSERT INTO gaps VALUES (?, ?, ?, ?)", (r['id'], self.run, time.time_ns(), r['reason']))
                return
            old = r['path']
            rows = self.db.execute(
                "SELECT id, path FROM notes WHERE deleted IS NULL AND (path=? OR substr(path,1,?)=?)",
                (old, len(old) + 1, old + '/')).fetchall()
            for note, path in rows:
                if r['op'] == 'delete':
                    self.db.execute("UPDATE notes SET deleted=? WHERE id=?", (time.time_ns(), note))
                else:
                    self.db.execute("UPDATE notes SET path=? WHERE id=?", (r['target'] + path[len(old):], note))

    def request(self, r):
        op = r['op']
        if op == 'capture':
            return self.capture(r)
        if op in ('rename', 'delete', 'gap'):
            return self.metadata(r)
        if op == 'sample':
            return self.history.sample(r)
        if op == 'search':
            return self.history.search(r)
        if op == 'pin':
            return self.history.pin(r)
        if op == 'pins':
            return self.history.pins()
        if op == 'resolve':
            return self.history.resolve(r['uri'])
        if op == 'unpin':
            return self.history.unpin(r['id'])
        if op == 'clean-plan':
            return self.history.plan(r['days'])
        if op == 'clean':
            return self.history.clean(r)
        if op == 'list':
            rows = self.db.execute("""
                SELECT s.id, n.path, n.deleted, s.reason, h.seq, v.time_ns, v.source
                FROM streams s JOIN notes n ON s.note=n.id JOIN heads h ON h.doc=s.id
                JOIN revisions v ON v.doc=s.id AND v.seq=h.seq ORDER BY v.id DESC
            """)
            return [dict(zip(('stream', 'path', 'deleted', 'reason', 'seq', 'time_ns', 'source'), row)) for row in rows]
        if op == 'page':
            rows = self.db.execute("""
                SELECT seq, time_ns FROM revisions WHERE doc=? AND seq<? ORDER BY seq DESC LIMIT 51
            """, (r['stream'], r['before'])).fetchall()
            return {'rows': rows[:50], 'next': rows[49][0] if len(rows) > 50 else None}
        if op == 'previous':
            seq = self.db.execute('SELECT max(seq) FROM revisions WHERE doc=? AND seq<?',
                                  (r['stream'], r['seq'])).fetchone()[0]
            return self.journal.recover(r['stream'], seq).decode() if seq else ''
        if op == 'read':
            return self.journal.recover(r['stream'], r['seq']).decode()
        projects = {
            'checkpoint': 'checkpoint', 'checkpoints': 'checkpoints', 'graph': 'graph',
            'make-draft': 'make_draft', 'drafts': 'drafts', 'proposal': 'proposal',
            'proposals': 'proposals', 'proposal-changes': 'changes', 'review-history': 'review_history',
            'review-hunks': 'review_hunks',
            'review-preview': 'preview', 'review-prepare': 'prepare_review',
            'review-adopted': 'adopted', 'backup': 'backup',
        }
        if op in projects:
            method = getattr(self.open_project(), projects[op])
            if op in ('graph', 'review-adopted', 'proposals', 'review-history'):
                return method(r['id'])
            if op == 'proposal-changes':
                return method(r['draft'], r['proposal'])
            if op in ('checkpoints', 'drafts'):
                return method()
            return method(r)
        if op == 'finish':
            with self.db:
                self.db.execute("UPDATE runs SET closed=? WHERE id=?", (time.time_ns(), self.run))
            return None
        raise ValueError('Unknown writer operation')


def send(message):
    print(json.dumps(message, ensure_ascii=True), flush=True)


if __name__ == '__main__':
    writer = Writer(*sys.argv[1:])
    try:
        unclean = writer.db.execute("SELECT count(*) FROM runs WHERE closed IS NULL AND id<>?",
                                    (writer.run,)).fetchone()[0]
        gaps = writer.db.execute("SELECT count(*) FROM gaps").fetchone()[0]
        send({'ready': True, 'unclean': unclean, 'gaps': gaps})
        for line in sys.stdin:
            try:
                result = writer.request(json.loads(line))
            except (ValueError, KeyError, OSError, RuntimeError) as error:
                send({'error': str(error)})
            else:
                send({'result': result})
    finally:
        writer.journal.close()
