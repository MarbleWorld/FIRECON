"""Single background publisher. Browser requests never build a raster pyramid."""
import json, math, os, threading, time, logging, hashlib
from pathlib import Path
import display

LO=float(os.getenv('FIRECON_DEFAULT_MIN','0'))
HI=float(os.getenv('FIRECON_DEFAULT_MAX','100'))
if not (math.isfinite(LO) and math.isfinite(HI) and LO<HI): raise ValueError('Invalid default color range')
ZOOM=int(os.getenv('FIRECON_PREWARM_ZOOM','7'))
if not 3<=ZOOM<=9: raise ValueError('FIRECON_PREWARM_ZOOM must be 3–9')
SCAN=max(.1,float(os.getenv('FIRECON_SCAN_SECONDS','5')))
SETTLE=max(0,float(os.getenv('FIRECON_SETTLE_SECONDS','30')))
RETRY=max(SCAN,float(os.getenv('FIRECON_RETRY_SECONDS','120')))
STYLE=hashlib.sha256(repr(('v3-render-1',LO,HI,ZOOM)).encode()).hexdigest()[:16]
log=logging.getLogger('uvicorn.error')

def manifest_path(rev): return display.CACHE/'published'/STYLE/(rev+'.json')
def permanent_tile(rev,z,x,y): return display.CACHE/'published_tiles'/STYLE/rev/str(z)/str(x)/(str(y)+'.png')
def atomic_write(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.'+str(threading.get_ident())+'.tmp')
    try: tmp.write_bytes(data); tmp.replace(path)
    finally: tmp.unlink(missing_ok=True)

def coords(lon,lat,z):
    n=2**z; lat=max(-85.05112878,min(85.05112878,lat));lon=max(-180,min(180,lon))
    return max(0,min(n-1,int((lon+180)/360*n))),max(0,min(n-1,int((1-math.asinh(math.tan(math.radians(lat)))/math.pi)/2*n)))

def tiles(bounds):
    w,s,e,n=bounds
    for z in range(ZOOM+1):
        x0,y0=coords(w,n,z);x1,y1=coords(e,s,z)
        for x in range(x0,x1+1):
            for y in range(y0,y1+1): yield z,x,y

class Publisher:
    def __init__(self, discover, metadata, render):
        self.discover=discover; self.metadata=metadata; self.render=render
        self.lock=threading.RLock();self.stop=threading.Event();self.thread=None
        self.ready={};self.observed={};self.failures={};self.states={};self.active=None

    def scan(self):
        result={}
        for d,p in self.discover().items():
            try:
                stamp=p.stat().st_mtime_ns;rev=display.revision(p,stamp)
                result[d]=(str(p),stamp,rev)
            except OSError: continue
        return result

    def restore(self, sources):
        # Manifest is written only after every default tile is committed.
        ready={}
        for d,(path,stamp,rev) in sources.items():
            try:
                with self.lock: existing=self.ready.get(d)
                if existing and existing['revision']==rev and display.display_path(path,rev).is_file() and manifest_path(rev).is_file():
                    ready[d]=existing;continue
                m=json.loads(manifest_path(rev).read_text(encoding='utf-8'))
                if m['revision']!=rev or m['style']!=STYLE or not display.display_path(path,rev).is_file(): continue
                if not all(permanent_tile(rev,*t).is_file() for t in tiles(m['metadata']['bounds'])):continue
                ready[d]=m
            except (OSError,ValueError,KeyError,TypeError):continue
        with self.lock:self.ready=ready

    def snapshot(self):
        with self.lock:
            ready=dict(self.ready); states={d:dict(s) for d,s in self.states.items()}; active=dict(self.active) if self.active else None
        # Avoid reporting a stale revision even between directory scans.
        for d,m in list(ready.items()):
            if not self.valid(m):ready.pop(d)
        return ready,states,active

    @staticmethod
    def valid(m):
        try:
            p=Path(m['path']); stamp=p.stat().st_mtime_ns
            return stamp==m['stamp'] and display.revision(p,stamp)==m['revision'] and display.display_path(p,m['revision']).is_file()
        except OSError:return False

    def lookup(self,date):
        with self.lock:m=self.ready.get(date)
        return m if m and self.valid(m) else None

    def publish(self,d,src):
        path,stamp,rev=src
        with self.lock:self.active={'date':d,'phase':'pyramid','done':0,'total':0}
        if not display.display_path(path,rev).is_file():display.build(path,stamp,rev)
        m=self.metadata(path,stamp,rev)
        jobs=list(tiles(m['bounds']))
        with self.lock:self.active={'date':d,'phase':'tiles','done':0,'total':len(jobs)}
        for i,(z,x,y) in enumerate(jobs,1):
            if self.stop.is_set():return
            dest=permanent_tile(rev,z,x,y)
            if not dest.is_file():atomic_write(dest,self.render(path,stamp,rev,z,x,y,LO,HI,'fire',False))
            with self.lock:self.active['done']=i
        record={'path':path,'stamp':stamp,'revision':rev,'style':STYLE,'metadata':m,'tile_count':len(jobs)}
        if not self.valid(record):raise RuntimeError('Source changed during publication; will retry the new revision')
        atomic_write(manifest_path(rev),json.dumps(record,allow_nan=False).encode())
        if self.scan().get(d)!=src: return
        with self.lock:self.ready[d]=record;self.states[d]={'state':'ready'}
        log.info('Published %s: %d permanent default tiles',d,len(jobs))

    def run(self):
        while not self.stop.is_set():
            try:
                sources=self.scan(); self.restore(sources); now=time.monotonic(); states={}; candidates=[]
                self.observed={d:v for d,v in self.observed.items() if d in sources}
                self.failures={k:v for k,v in self.failures.items() if any(src[2]==k for src in sources.values())}
                for d,src in sources.items():
                    path,stamp,rev=src
                    if self.lookup(d):states[d]={'state':'ready'};continue
                    last=self.observed.get(d)
                    if not last or last[0]!=rev:self.observed[d]=(rev,now);last=self.observed[d]
                    fail=self.failures.get(rev)
                    if fail and now-fail[0]<RETRY:states[d]={'state':'error','message':fail[1]};continue
                    if now-last[1]<SETTLE or time.time()-stamp/1e9<SETTLE:states[d]={'state':'settling'};continue
                    states[d]={'state':'queued'};candidates.append(d)
                with self.lock:self.states=states
                if candidates:
                    # Newest first; all remaining dates are eventually processed.
                    d=max(candidates);src=sources[d]
                    try:self.publish(d,src);self.failures.pop(src[2],None)
                    except Exception as exc:
                        log.exception('Publication failed for %s',d)
                        self.failures[src[2]]=(time.monotonic(),str(exc))
                        with self.lock:self.states[d]={'state':'error','message':'Preparation failed; see desktop server log. Retrying automatically.'}
                    finally:
                        with self.lock:self.active=None
                    continue
            except Exception:log.exception('Publisher scan failed; retrying')
            self.stop.wait(SCAN)

    def start(self):
        self.stop.clear();self.restore(self.scan());self.thread=threading.Thread(target=self.run,name='firecon-publisher',daemon=True);self.thread.start()
    def close(self):
        self.stop.set()
        # Complete an in-progress atomic COG write before exiting normally.
        if self.thread:self.thread.join()
