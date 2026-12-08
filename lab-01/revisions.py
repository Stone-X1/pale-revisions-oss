"""Experimental local-only dual history. Synthetic fixtures only; no installation."""
from __future__ import annotations
import argparse, difflib, hashlib, json, os, queue, sqlite3, stat, subprocess, sys, tempfile, threading, time, unicodedata
from pathlib import Path

EXCLUDED={'.git','.obsidian','.trash','.ds_store'}

def digest(data): return hashlib.sha256(data).hexdigest()
def excluded(name): return name.casefold() in EXCLUDED or name.startswith('._')
def signature(s): return (s.st_dev,s.st_ino,s.st_mode,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
def read_tree(root):
    """Best effort only. Fail closed for unreadable/unstable trees; no source writes."""
    root=Path(root); start=root.stat(); result={}; seen=set()
    def walk(directory):
        before=directory.stat()
        for p in sorted(directory.iterdir()):
            if excluded(p.name): continue
            st=p.lstat(); rel=p.relative_to(root).as_posix(); key=unicodedata.normalize('NFC',rel).casefold()
            if key in seen: raise RuntimeError('Path collision')
            seen.add(key)
            if p.name.endswith('.icloud') or getattr(st,'st_flags',0)&getattr(stat,'SF_DATALESS',0): raise RuntimeError('Offline placeholder')
            if stat.S_ISDIR(st.st_mode): walk(p)
            elif stat.S_ISREG(st.st_mode):
                with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW),'rb') as f:
                    a=os.fstat(f.fileno()); data=f.read(); b=os.fstat(f.fileno())
                if signature(st)!=signature(a) or signature(a)!=signature(b) or signature(b)!=signature(p.lstat()): raise RuntimeError('File changed during scan')
                result[rel]=(data, '100755' if st.st_mode&0o111 else '100644')
            else: raise RuntimeError('Nonregular file')
        if signature(before)!=signature(directory.stat()): raise RuntimeError('Directory changed during scan')
    walk(root)
    if signature(start)!=signature(root.stat()): raise RuntimeError('Root changed during scan')
    if not any(x.lower().endswith('.md') for x in result): raise RuntimeError('No Markdown files; refusing empty snapshot')
    return result

def scan(root):
    a=read_tree(root); b=read_tree(root)
    if a!=b: raise RuntimeError('Workspace changed between inventories')
    return a

def git_environment():
    env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_SYSTEM=os.devnull,GIT_TERMINAL_PROMPT='0',GIT_AUTHOR_NAME='PALE Revisions Lab',GIT_AUTHOR_EMAIL='lab@localhost',GIT_COMMITTER_NAME='PALE Revisions Lab',GIT_COMMITTER_EMAIL='lab@localhost',GIT_OPTIONAL_LOCKS='0')
    return env

class GitHistory:
    def __init__(self, repo, create=False):
        self.repo=Path(repo).resolve()
        if create:
            if self.repo.exists(): raise RuntimeError('New repo required')
            self.repo.mkdir(mode=0o700)
            self.git('init','--bare','--initial-branch=main')
        if self.git('rev-parse','--is-bare-repository').strip()!=b'true': raise RuntimeError('Expected trusted bare repo')
    def git(self,*args,data=None,index=None,allow=False):
        env=git_environment()
        if index: env['GIT_INDEX_FILE']=str(index)
        p=subprocess.run(['git','--git-dir',str(self.repo),'-c','core.hooksPath=/dev/null','-c','commit.gpgsign=false',*args],input=data,capture_output=True,env=env,timeout=30)
        if p.returncode and not allow: raise RuntimeError(p.stderr.decode(errors='replace'))
        return p.stdout if p.returncode==0 else None
    def resolve(self,ref): return self.git('rev-parse','--verify','--end-of-options',ref+'^{commit}').decode().strip()
    def head(self):
        a=self.git('rev-parse','--verify','refs/heads/main',allow=True); return a.decode().strip() if a else None
    def build_tree(self,files,prefix=""):
        with tempfile.TemporaryDirectory() as tmp:
            idx=Path(tmp)/'index'; rows=[]
            for name,(data,mode) in sorted(files.items()):
                oid=self.git('hash-object','-w','--stdin',data=data).strip()
                rows.append(mode.encode()+b' '+oid+b'\t'+(prefix+name).encode()+b'\0')
            self.git('update-index','-z','--index-info',data=b''.join(rows),index=idx)
            return self.git('write-tree',index=idx).decode().strip()
    def capture(self,files,message):
        old=self.head()
        tree=self.build_tree(files,'workspace/')
        if old and self.git('rev-parse',old+'^{tree}').decode().strip()==tree: return old,False
        commit=self.git('commit-tree',tree,*(['-p',old] if old else []),'-m',message).decode().strip()
        self.git('update-ref','refs/heads/main',commit,old or '0'*len(commit)); return commit,True
    def files(self,ref,*,manifest=False):
        commit=self.resolve(ref); out={}
        for row in self.git('ls-tree','-r','-z',commit).split(b'\0'):
            if not row: continue
            meta,path=row.split(b'\t',1); mode,kind,oid=meta.split(); path=path.decode()
            if manifest and path=='manifest.json' and kind==b'blob' and mode==b'100644': continue
            if not path.startswith('workspace/') or kind!=b'blob' or mode not in (b'100644',b'100755'): raise RuntimeError('Unsupported tree')
            name=path[len('workspace/'):]; safe_path(name); out[name]=(oid.decode(),mode.decode())
        return out
    def content(self,ref,name):
        safe_path(name); oid,_=self.files(ref)[name]; return self.git('cat-file','blob',oid)
    def history(self):
        if not self.head(): return []
        rows=self.git('log','--format=%H%x00%aI%x00%s','refs/heads/main').decode().splitlines()
        return [dict(zip(('commit','time','message'),x.split('\0',2))) for x in rows]
    def changes(self,older,newer):
        a=self.files(older); b=self.files(newer); deleted=set(a)-set(b); added=set(b)-set(a); changes=[]
        for x in sorted(deleted.copy()):
            matches=[y for y in added if b[y]==a[x]]
            if len(matches)==1 and sum(a[z]==a[x] for z in deleted)==1:
                y=matches[0]; changes.append({'kind':'R','path':y,'old_path':x}); deleted.remove(x);added.remove(y)
        changes += [{'kind':'D','path':x} for x in sorted(deleted)] + [{'kind':'A','path':x} for x in sorted(added)]
        changes += [{'kind':'M','path':x} for x in sorted(set(a)&set(b)) if a[x]!=b[x]]
        return changes

def safe_path(name):
    if not name or '\\' in name or any(x in ('','.','..') or x.casefold()=='.git' for x in name.split('/')): raise ValueError('Invalid relative file path')

class Engine:
    def __init__(self,source,state):
        self.source=Path(source).resolve(strict=True); self.state=Path(state).resolve()
        if self.source==self.state or self.source in self.state.parents or self.state in self.source.parents: raise ValueError('State and source must be separate')
        if self.source==Path.home() or self.source==Path('/'): raise ValueError('Unsafe source')
        self.state.mkdir(mode=0o700,parents=True,exist_ok=True)
        identity=(self.source.stat().st_dev,self.source.stat().st_ino)
        binding=self.state/'binding.json'
        expected={'source':str(self.source),'identity':list(identity)}
        if binding.exists() and json.loads(binding.read_text())!=expected: raise RuntimeError('Source identity changed')
        if not binding.exists(): binding.write_text(json.dumps(expected))
        self.identity=identity
        self.db=sqlite3.connect(self.state/'local.sqlite3'); self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript('''CREATE TABLE IF NOT EXISTS blob (hash TEXT PRIMARY KEY, data BLOB NOT NULL); CREATE TABLE IF NOT EXISTS entry (id INTEGER PRIMARY KEY, path TEXT NOT NULL, hash TEXT REFERENCES blob(hash), kind TEXT NOT NULL, time REAL NOT NULL); CREATE TABLE IF NOT EXISTS current (path TEXT PRIMARY KEY, hash TEXT NOT NULL);''')
        repo=self.state/'project.git'
        if not repo.exists() and self.db.execute('SELECT 1 FROM entry LIMIT 1').fetchone():
            self.db.close(); raise RuntimeError('Project history missing; refuse reset')
        self.git=GitHistory(repo,create=not repo.exists())
        self.latest=None; self.pending=False
    def observe(self,when=None):
        st=self.source.stat()
        if (st.st_dev,st.st_ino)!=self.identity: raise RuntimeError('Source replaced')
        files=scan(self.source); when=time.time() if when is None else when
        prior=dict(self.db.execute('SELECT path,hash FROM current')); current={p:digest(v[0]) for p,v in files.items() if p.lower().endswith('.md')}
        with self.db:
            for p in sorted(set(prior)|set(current)):
                if prior.get(p)==current.get(p): continue
                h=current.get(p); kind='deleted' if h is None else 'created' if p not in prior else 'modified'
                if h:
                    self.db.execute('INSERT OR IGNORE INTO blob VALUES (?,?)',(h,files[p][0])); self.db.execute('INSERT OR REPLACE INTO current VALUES (?,?)',(p,h))
                else: self.db.execute('DELETE FROM current WHERE path=?',(p,))
                self.db.execute('INSERT INTO entry(path,hash,kind,time) VALUES (?,?,?,?)',(p,h,kind,when))
        self.latest=files
        # A restart can leave SQLite ahead of Git; compare actual project tree, not only local entries.
        self.pending=True
        return files
    def checkpoint(self,message='Automatic writing session'):
        # Fresh validated scan: don't commit stale cached source state.
        self.observe(); commit,changed=self.git.capture(self.latest,message); self.pending=False; return commit,changed
    def timeline(self):
        return [dict(zip(('id','path','hash','kind','time'),r)) for r in self.db.execute('SELECT id,path,hash,kind,time FROM entry ORDER BY id DESC')]
    def local_content(self,id):
        r=self.db.execute('SELECT b.data FROM entry e JOIN blob b ON b.hash=e.hash WHERE e.id=?',(id,)).fetchone(); return r[0] if r else None
    def close(self): self.db.close()

class Debounce:
    """Deterministic clock; local after quiet interval or max delay; project at session boundary."""
    def __init__(self,quiet=.25,local_max=1.,project_quiet=2.,project_max=5.):
        self.q=quiet;self.lm=local_max;self.pq=project_quiet;self.pm=project_max; self.first=self.last=self.session=self.project_last=None
    def event(self,now):
        if self.first is None:self.first=now
        if self.session is None:self.session=now
        self.last=self.project_last=now
    def due(self,now):
        local=self.first is not None and (now-self.last>=self.q or now-self.first>=self.lm)
        project=self.session is not None and (now-self.project_last>=self.pq or now-self.session>=self.pm)
        return local,project
    def local_done(self): self.first=self.last=None
    def project_done(self): self.session=self.project_last=None

def event_loop(engine,events,stop,*,clock=time.monotonic,reconcile=30,settings=None,ready=None):
    d=settings or Debounce(); engine.checkpoint('Initial / restart reconciliation'); last=clock(); retry_after=0
    if ready: ready.set()
    while not stop.is_set():
        try: item=events.get(timeout=.05)
        except queue.Empty: item=None
        now=clock()
        if item == 'WATCHER_EXIT': raise RuntimeError('OS watcher exited; restart and reconcile')
        if item is not None: d.event(now)
        if now-last>=reconcile: d.event(now); last=now
        if now<retry_after: continue
        local,project=d.due(now)
        try:
            if project: engine.checkpoint();d.project_done();d.local_done()
            elif local: engine.observe();d.local_done()
        except (OSError,RuntimeError) as e:
            print('Capture refused; retry pending:',e,file=sys.stderr);retry_after=now+.5
    # No final write on failure or shutdown: reconcile on next startup.

def watch(source,state,seconds):
    # Start OS watcher first, then scan; no gap before initial capture.
    child=subprocess.Popen(['node',str(Path(__file__).with_name('watcher.mjs')),str(source)],stdout=subprocess.PIPE,text=True)
    if child.stdout.readline().strip()!='READY': child.terminate();raise RuntimeError('Watcher startup failed')
    events=queue.Queue(); stop=threading.Event()
    def reader():
        for line in child.stdout: events.put(line)
        if not stop.is_set(): events.put('WATCHER_EXIT')
    threading.Thread(target=reader,daemon=True).start()
    timer=threading.Timer(seconds,stop.set);timer.start(); engine=Engine(source,state)
    try: event_loop(engine,events,stop)
    finally:
        stop.set();timer.cancel();child.terminate();child.wait();engine.close()

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('source',type=Path); p.add_argument('state',type=Path);p.add_argument('--seconds',type=float,default=20);a=p.parse_args();os.umask(0o077);watch(a.source,a.state,a.seconds)
