"""Historical wiki-link graph and explicit immutable version references."""
import json
import posixpath
import re
from pathlib import PurePosixPath


def wiki_links(text):
    """Small literal subset, not a full Markdown parser. Ignore fenced/code/comment text.
    Return link target and codepoint offset; anchors are not resolved by this prototype.
    """
    fence = None
    comment = False
    code = 0
    offset = 0
    frontmatter = text.startswith('---\n') or text.startswith('---\r\n')
    for line in text.splitlines(keepends=True):
        if frontmatter:
            if offset and line.strip() in ('---', '...'):
                frontmatter = False
            offset += len(line)
            continue
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line.rstrip('\r\n'))
        if not comment and not code and marker:
            run, rest = marker.groups()
            if fence is None:
                fence = run
                offset += len(line)
                continue
            if run[0] == fence[0] and len(run) >= len(fence) and not rest.strip():
                fence = None
            offset += len(line)
            continue
        if fence is not None or (not comment and not code and (line.startswith('    ') or line.startswith('\t'))):
            offset += len(line)
            continue
        i = 0
        while i < len(line):
            if comment:
                end = line.find('%%', i)
                if end < 0:
                    break
                comment = False; i = end + 2; continue
            if line[i] == '`':
                end = i + 1
                while end < len(line) and line[end] == '`': end += 1
                run = end - i
                if not code: code = run
                elif code == run: code = 0
                i = end; continue
            if code:
                i += 1; continue
            if line[i] == '\\':
                i += 2; continue
            if line.startswith('%%', i):
                comment = True; i += 2; continue
            if line.startswith('[[', i):
                end = line.find(']]', i + 2)
                if end >= 0:
                    raw = line[i + 2:end]
                    if raw and '[' not in raw and ']' not in raw:
                        yield raw, offset + i
                    i = end + 2; continue
            i += 1
        offset += len(line)


class Graph:
    def __init__(self, store, state, projection='disk'):
        if projection not in ('disk', 'draft-preferred'):
            raise ValueError('Choose a historical projection')
        self.s, self.state, self.projection = store, state, projection
        self.entries = store.state(state)
        self.paths = {}; self.names = {}
        for d,e in self.entries.items():
            if not e.path.lower().endswith('.md'): continue
            p=e.path[:-3]; self.paths.setdefault(p,[]).append(d)
            self.names.setdefault(PurePosixPath(p).name,[]).append(d)

    def resolve(self, source, raw):
        target = raw.split('|', 1)[0].strip()
        path, sep, anchor = target.partition('#')
        if path.lower().endswith('.md'): path=path[:-3]
        if not path and sep:
            matches = [source]
        elif path.startswith(('./', '../')):
            key = posixpath.normpath(posixpath.join(posixpath.dirname(self.entries[source].path), path))
            matches = self.paths.get(key,[])
        elif '/' in path:
            matches = self.paths.get(path,[])
        else:
            matches = self.names.get(path, [])
        return dict(status='resolved' if len(matches)==1 else 'ambiguous' if matches else 'missing',
                    target=matches[0] if len(matches)==1 else None, candidates=sorted(matches),
                    anchor=anchor if sep else None, anchor_verified=False if sep else None)

    def build(self):
        nodes=[]; edges=[]; parsed={}
        for doc, e in sorted(self.entries.items()):
            track = 'draft' if self.projection=='draft-preferred' and e.draft else 'disk'
            oid = getattr(e, track)
            nodes.append(dict(doc=doc,path=e.path,track=track,hash=oid,available=oid is not None))
            if oid is None or not e.path.lower().endswith('.md'): continue
            if oid not in parsed: parsed[oid]=list(wiki_links(self.s.content(oid)))
            for raw,offset in parsed[oid]:
                edges.append(dict(source=doc,source_hash=oid,raw=raw,offset=offset,**self.resolve(doc,raw)))
        return dict(state=self.state,projection=self.projection,nodes=nodes,edges=edges)


class References:
    def __init__(self, store):
        self.s = store
        self.db = store.db
        self.archive = self.db.execute("SELECT value FROM metadata WHERE key='archive'").fetchone()[0]
        self.db.execute('CREATE TABLE IF NOT EXISTS fixed_refs(name TEXT PRIMARY KEY,target TEXT NOT NULL,source TEXT)')

    def make(self, state, doc, track):
        if track not in ('disk','draft'): raise ValueError('Invalid track')
        e = self.s.state(state)[doc]; oid = getattr(e,track)
        if oid is None: raise ValueError('Track not recorded')
        return dict(archive=self.archive,state=state,doc=doc,path=e.path,track=track,hash=oid)

    def validate(self, ref):
        exact = self.make(ref['state'],ref['doc'],ref['track'])
        if any(ref.get(k)!=v for k,v in exact.items()): raise ValueError('Reference mismatch')
        return exact

    def read(self, ref):
        return self.s.content(self.validate(ref)['hash'])

    def add(self, name, target, source=None):
        if not isinstance(name,str) or not name.strip() or len(name)>160: raise ValueError('Invalid reference name')
        with self.s.operation():
            t = self.validate(target); s = self.validate(source) if source is not None else None
            self.db.execute('INSERT INTO fixed_refs VALUES (?,?,?)',(name,json.dumps(t,ensure_ascii=False),json.dumps(s,ensure_ascii=False) if s else None))
        return self.get(name)

    def get(self,name):
        row=self.db.execute('SELECT target,source FROM fixed_refs WHERE name=?',(name,)).fetchone()
        if row is None: raise KeyError(name)
        return dict(name=name,target=json.loads(row[0]),source=json.loads(row[1]) if row[1] else None)

    def compare(self, ref, state):
        ref=self.validate(ref); e=self.s.state(state).get(ref['doc'])
        if e is None: return dict(status='absent',current=None)
        oid=getattr(e,ref['track'])
        if oid is None: return dict(status='track-unavailable',current=None)
        moved=e.path!=ref['path']; changed=oid!=ref['hash']
        return dict(status='changed-and-moved' if moved and changed else 'changed' if changed else 'moved' if moved else 'unchanged',current=self.make(state,ref['doc'],ref['track']))
