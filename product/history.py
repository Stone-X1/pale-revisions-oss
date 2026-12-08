"""Retained versions, references and the rebuildable literal search index."""
import json
import re
import sqlite3
import shutil
import time
import uuid

from journal import pack, sha, validate_text

DAY_NS = 86400 * 10**9


class History:
    def __init__(self, writer):
        self.writer = writer
        self.db = writer.db
        self.journal = writer.journal
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS disk_streams (note TEXT PRIMARY KEY, stream TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS pins (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, stream TEXT NOT NULL, seq INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS protected_versions (
                owner TEXT NOT NULL, stream TEXT NOT NULL, seq INTEGER NOT NULL,
                PRIMARY KEY(owner, stream, seq)
            );
            CREATE TABLE IF NOT EXISTS maintenance (
                id TEXT PRIMARY KEY, report TEXT NOT NULL
            );
        """)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO settings VALUES ('archive', ?)", (uuid.uuid4().hex,))
        self.archive = self.db.execute("SELECT value FROM settings WHERE key='archive'").fetchone()[0]
        try:
            self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS text_index USING fts5(text, tokenize='trigram')")
        except sqlite3.OperationalError as error:
            if not any(
                message in str(error) for message in ('no such module', 'no such tokenizer')
            ):
                raise
            self.fts = False
        else:
            self.fts = True

    def sample(self, request):
        event = request['id']
        raw = validate_text(request['text'])
        prior = self.db.execute("SELECT seq, hash FROM revisions WHERE event=?", (event,)).fetchone()
        if prior:
            if prior[1] != sha(raw):
                raise ValueError('磁盘采样 ID 已被使用')
            return prior[0]
        path = request['path']
        row = self.db.execute("""
            SELECT n.id, s.stream, h.seq, h.hash FROM notes n
            LEFT JOIN disk_streams s ON s.note=n.id LEFT JOIN heads h ON h.doc=s.stream
            WHERE n.path=? AND n.deleted IS NULL
        """, (path,)).fetchone()
        note, stream, seq, base = row or (uuid.uuid4().hex, None, None, None)
        if base == sha(raw):
            return seq
        stream = stream or uuid.uuid4().hex
        seq = (seq or 0) + 1

        def register(db):
            db.execute("INSERT OR IGNORE INTO notes VALUES (?, ?, NULL)", (note, path))
            db.execute("INSERT OR IGNORE INTO streams VALUES (?, ?, '磁盘采样')", (stream, note))
            db.execute("INSERT OR IGNORE INTO disk_streams VALUES (?, ?)", (note, stream))

        self.journal.batch([dict(doc=stream, seq=seq, event=event, base=base, source='disk-saved',
                                 text=request['text'])], finalize=register)
        return seq

    def reference(self, stream, seq):
        row = self.db.execute("""
            SELECT s.note,n.path,v.source,v.hash FROM revisions v
            JOIN streams s ON s.id=v.doc JOIN notes n ON n.id=s.note WHERE v.doc=? AND v.seq=?
        """, (stream, seq)).fetchone()
        if not row:
            raise ValueError('版本不存在或已清理')
        note, path, source, digest = row
        return dict(archive=self.archive, note=note, path=path, stream=stream, seq=seq, source=source, hash=digest,
                    uri=f'pale-revisions:{self.archive}/{note}/{stream}/{seq}/{source}/{digest}')

    def pin(self, r):
        ref = self.reference(r['stream'], r['seq'])
        self.journal.recover(ref['stream'], ref['seq'])
        name = r.get('name', '').strip()[:120] or ref['path']
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO pins VALUES (?,?,?,?)", (r['id'], name, ref['stream'], ref['seq']))
            actual = self.db.execute("SELECT stream,seq FROM pins WHERE id=?", (r['id'],)).fetchone()
            if actual != (ref['stream'], ref['seq']):
                raise ValueError('固定引用 ID 已被使用')
        return ref

    def pins(self):
        return [dict(self.reference(stream, seq), id=pin, name=name)
                for pin, name, stream, seq in self.db.execute("SELECT * FROM pins ORDER BY rowid DESC")]

    def resolve(self, uri):
        match = re.fullmatch(r'pale-revisions:([a-f0-9]{32})/([a-f0-9]{32})/([a-f0-9-]{32,36})/([1-9][0-9]*)/(disk-saved|editor-draft)/([a-f0-9]{64})', uri)
        if not match:
            raise ValueError('无法识别历史引用')
        archive, note, stream, seq, source, digest = match.groups()
        if archive != self.archive:
            raise ValueError('该引用属于另一历史库')
        ref = self.reference(stream, int(seq))
        if (ref['note'], ref['source'], ref['hash']) != (note, source, digest):
            raise ValueError('历史引用校验失败')
        self.journal.recover(stream, int(seq))
        return ref

    def unpin(self, key):
        with self.db:
            self.db.execute('DELETE FROM pins WHERE id=?', (key,))

    def search(self, request):
        query = request['query']
        if not isinstance(query, str) or not 1 <= len(query) <= 200 or '\0' in query:
            raise ValueError('请输入 1–200 个字符')
        top = self.db.execute("SELECT coalesce(max(id),0) FROM revisions").fetchone()[0]
        through = min(top, request.get('through') or top)
        after = request.get('after', through + 1)
        # Bound each page, including a page without matches. Use FTS only for
        # the window whose retained versions have all been indexed.
        candidates = self.db.execute("""
            SELECT id,doc,seq FROM revisions WHERE id<? AND id<=? ORDER BY id DESC LIMIT 25
        """, (after, through)).fetchall()
        window = candidates[:24]
        if not window:
            return dict(rows=[], next=None, through=through, scanned=0)
        hits = []
        if self.fts and len(query) >= 3:
            with self.db:
                for row, stream, seq in window:
                    if self.db.execute("SELECT 1 FROM text_index WHERE rowid=?", (row,)).fetchone() is None:
                        text = self.journal.recover(stream, seq).decode()
                        self.db.execute("INSERT INTO text_index(rowid,text) VALUES (?,?)", (row, text))
            match = '"' + query.replace('"', '""') + '"'
            ids = {row for row, in self.db.execute("""
                SELECT rowid FROM text_index WHERE text_index MATCH ? AND rowid BETWEEN ? AND ?
                    AND instr(text,?)>0
            """, (match, window[-1][0], window[0][0], query))}
            hits = [(stream, seq) for row, stream, seq in window if row in ids]
        else:
            hits = [(stream, seq) for _, stream, seq in window if query in self.journal.recover(stream, seq).decode()]
        return dict(rows=[self.reference(*hit) for hit in hits], next=window[-1][0] if len(candidates) > 24 else None,
                    through=through, scanned=len(window))

    def candidates(self, cutoff):
        return self.db.execute("""
            SELECT v.id, v.doc, v.seq FROM revisions v JOIN heads h ON h.doc=v.doc
            WHERE v.source='disk-saved' AND v.time_ns<? AND v.seq<h.seq
            AND NOT EXISTS (SELECT 1 FROM pins p WHERE p.stream=v.doc AND p.seq=v.seq)
            AND NOT EXISTS (SELECT 1 FROM protected_versions p WHERE p.stream=v.doc AND p.seq=v.seq)
            ORDER BY v.id
        """, (cutoff,)).fetchall()

    def plan(self, days):
        if type(days) is not int or not 1 <= days <= 36500:
            raise ValueError('保留天数须为 1–36500 的整数')
        cutoff = time.time_ns() - days * DAY_NS
        rows = self.candidates(cutoff)
        return dict(cutoff=str(cutoff), count=len(rows), token=sha(json.dumps(rows).encode()))

    def clean(self, r):
        prior = self.db.execute("SELECT report FROM maintenance WHERE id=?", (r['id'],)).fetchone()
        if prior:
            return json.loads(prior[0])
        rows = self.candidates(int(r['cutoff']))
        if sha(json.dumps(rows).encode()) != r['token']:
            raise ValueError('保留范围已变化，请重新预览')
        filename = self.journal.state / 'journal.sqlite3'
        if rows and shutil.disk_usage(filename.parent).free < 2 * filename.stat().st_size + 1024**2:
            raise ValueError('可用空间不足，清理已推迟')
        remove = {(stream, seq) for _, stream, seq in rows}
        anchors = {}
        for _, stream, seq in rows:
            following = (stream, seq + 1)
            if following in remove:
                continue
            record = self.db.execute("SELECT kind FROM revisions WHERE doc=? AND seq=?", following).fetchone()
            if record and record[0] != 'full':
                anchors[following] = self.journal.recover(*following)
        report = dict(removed=len(rows), anchors=len(anchors))
        with self.db:
            for (stream, seq), text in anchors.items():
                self.db.execute("""
                    UPDATE revisions SET kind='full', payload=?, pos=0, removed=0 WHERE doc=? AND seq=?
                """, (pack(text), stream, seq))
            if self.fts:
                self.db.executemany("DELETE FROM text_index WHERE rowid=?", [(row,) for row, _, _ in rows])
            self.db.executemany("DELETE FROM revisions WHERE id=?", [(row,) for row, _, _ in rows])
            for stream, seq in anchors:
                if self.journal.recover(stream, seq) != anchors[stream, seq]:
                    raise ValueError('重锚校验失败')
            self.db.execute("INSERT INTO maintenance VALUES (?,?)", (r['id'], json.dumps(report)))
        # Compaction is independent of the committed logical deletion.
        if rows:
            try:
                self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                self.db.execute("VACUUM")
                self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                report['compaction'] = '空间回收失败，可稍后重试'
        return report
