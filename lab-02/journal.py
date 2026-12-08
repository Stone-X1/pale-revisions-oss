"""Lab 02: ordered, lossless captured document states, local-only. Synthetic use only."""
import hashlib, json, os, sqlite3, zlib, fcntl, time
from pathlib import Path

MAX_TEXT=4*1024*1024
CHECKPOINT=128

def sha(b): return hashlib.sha256(b).hexdigest()
def pack(b): return zlib.compress(b,6)
def validate_text(t):
    if not isinstance(t,str): raise ValueError('Text required')
    b=t.encode('utf-8','strict')
    if len(b)>MAX_TEXT: raise ValueError('Document exceeds lab limit')
    return b

def delta(a,b):
    # One contiguous byte replacement. Correct for multiple disjoint edits, though less compact.
    n=min(len(a),len(b)); lo,hi=0,n
    while lo<hi:
        mid=(lo+hi+1)//2
        if a[:mid]==b[:mid]:lo=mid
        else:hi=mid-1
    p=lo;lo,hi=0,n-p
    while lo<hi:
        mid=(lo+hi+1)//2
        if a[-mid:]==b[-mid:]:lo=mid
        else:hi=mid-1
    s=lo
    return p,len(a)-p-s,b[p:len(b)-s if s else len(b)]

def apply(a,p,d,b):
    if not (0<=p<=len(a) and 0<=d<=len(a)-p): raise ValueError('Corrupt patch range')
    return a[:p]+b+a[p+d:]

def apply_utf16(before, changes):
    raw=before.decode('utf-8').encode('utf-16-le'); chunks=[]; prev=0
    if not isinstance(changes,list): raise ValueError('Changes must be a list')
    for c in changes:
        a,b=c['from'],c['to']
        if type(a) is not int or type(b) is not int or not prev<=a<=b<=len(raw)//2: raise ValueError('Invalid UTF-16 range')
        # Reject splitting a surrogate pair at either boundary.
        raw[:2*a].decode('utf-16-le'); raw[:2*b].decode('utf-16-le')
        chunks.extend((raw[2*prev:2*a],validate_text(c['insert']).decode().encode('utf-16-le')));prev=b
    chunks.append(raw[2*prev:]); return validate_text(b''.join(chunks).decode('utf-16-le'))

class Journal:
    def __init__(self,state):
        self.state=Path(state).resolve(); self.state.mkdir(mode=0o700,parents=True,exist_ok=True)
        if self.state.stat().st_uid!=os.getuid() or self.state.stat().st_mode&0o077: raise ValueError('Private state required (0700)')
        self.lock=open(self.state/'writer.lock','a+b'); self.db=None
        try:
            fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.db=sqlite3.connect(self.state/'journal.sqlite3'); self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('PRAGMA synchronous=FULL');self.db.execute('PRAGMA foreign_keys=ON')
            self.db.executescript('''CREATE TABLE IF NOT EXISTS revisions(id INTEGER PRIMARY KEY, doc TEXT NOT NULL, seq INTEGER NOT NULL, event TEXT UNIQUE NOT NULL, request TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL, payload BLOB NOT NULL, pos INTEGER NOT NULL, removed INTEGER NOT NULL, hash TEXT NOT NULL, time_ns INTEGER NOT NULL, UNIQUE(doc,seq)); CREATE TABLE IF NOT EXISTS heads(doc TEXT PRIMARY KEY, seq INTEGER NOT NULL, hash TEXT NOT NULL);''')
            self.cache={}
        except BaseException:
            if self.db: self.db.close()
            self.lock.close();raise
    def close(self): self.db.close();self.lock.close()
    def recover(self,doc,seq):
        first=self.db.execute("SELECT max(seq) FROM revisions WHERE doc=? AND seq<=? AND kind='full'",(doc,seq)).fetchone()[0]
        if first is None: raise KeyError((doc,seq))
        prev=first-1; data=b''
        for n,k,payload,p,d,h in self.db.execute('SELECT seq,kind,payload,pos,removed,hash FROM revisions WHERE doc=? AND seq BETWEEN ? AND ? ORDER BY seq',(doc,first,seq)):
            if n!=prev+1: raise ValueError('Missing revision')
            value=zlib.decompress(payload)
            if k not in ('full','delta'): raise ValueError('Unknown codec')
            data=value if k=='full' else apply(data,p,d,value)
            if sha(data)!=h: raise ValueError('Integrity mismatch')
            prev=n
        if prev!=seq: raise KeyError((doc,seq))
        return data
    def batch(self,events,*,finalize=None):
        if not isinstance(events,list) or not 1<=len(events)<=512: raise ValueError('Invalid batch size')
        staged={}; result=[]
        with self.db:
            for e in events:
                if set(e)-{'doc','event','seq','base','source','text','changes'}: raise ValueError('Unknown fields')
                doc=e['doc']; event=e['event'];seq=e['seq'];src=e['source']
                if not isinstance(doc,str) or not doc or len(doc)>1024 or not isinstance(event,str) or not event or len(event)>128 or type(seq) is not int or seq<1 or src not in ('editor-draft','disk-saved'): raise ValueError('Invalid event identity')
                if ('text' in e)==('changes' in e): raise ValueError('Choose text or changes')
                request=sha(json.dumps(e,sort_keys=True,ensure_ascii=True,separators=(',',':')).encode())
                prior=self.db.execute('SELECT request,hash FROM revisions WHERE event=?',(event,)).fetchone()
                if prior:
                    if prior[0]!=request: raise ValueError('Event ID reused with different payload')
                    result.append({'event':event,'hash':prior[1],'duplicate':True});continue
                h=self.db.execute('SELECT seq,hash FROM heads WHERE doc=?',(doc,)).fetchone()
                if seq!=(h[0]+1 if h else 1) or e['base']!=(h[1] if h else None): raise ValueError('Sequence or base mismatch; resync explicitly')
                a=staged.get(doc,self.cache.get(doc))
                if a is None: a=self.recover(doc,h[0]) if h else b''
                if h and sha(a)!=h[1]: raise ValueError('Cache mismatch')
                if 'changes' in e and not h: raise ValueError('Initial full document required')
                b=validate_text(e['text']) if 'text' in e else apply_utf16(a,e['changes'])
                p,d,insert=delta(a,b); full=pack(b); diff=pack(insert)
                if seq==1 or (seq-1)%CHECKPOINT==0 or len(diff)+16>=len(full): k,p,d,payload='full',0,0,full
                else: k,payload='delta',diff
                digest=sha(b)
                self.db.execute('INSERT INTO revisions(doc,seq,event,request,source,kind,payload,pos,removed,hash,time_ns) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(doc,seq,event,request,src,k,payload,p,d,digest,time.time_ns()))
                self.db.execute('INSERT INTO heads VALUES(?,?,?) ON CONFLICT(doc) DO UPDATE SET seq=excluded.seq,hash=excluded.hash',(doc,seq,digest))
                staged[doc]=b;result.append({'event':event,'hash':digest,'duplicate':False})
            if finalize is not None: finalize(self.db)
        # ACK is returned only after commit. Cache is untouched on rollback.
        self.cache.update(staged); return result
    def timeline(self,doc,after=0,limit=100):
        if type(limit) is not int or not 1<=limit<=500: raise ValueError('Page size')
        return [dict(zip(('seq','source','kind','hash','time_ns'),r)) for r in self.db.execute('SELECT seq,source,kind,hash,time_ns FROM revisions WHERE doc=? AND seq>? ORDER BY seq LIMIT ?',(doc,after,limit))]
