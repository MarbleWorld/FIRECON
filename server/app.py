"""Read-only Firecon raster API. Run from server/ with uvicorn app:app."""
import os, re, io, math, asyncio
from contextlib import asynccontextmanager, suppress
import display, publisher
import analysis_tools, temporal
from datetime import datetime
from pathlib import Path
from functools import lru_cache
import numpy as np
import rasterio as rio
from rasterio.vrt import WarpedVRT
from rasterio.enums import Resampling
from rasterio.transform import from_bounds, Affine
from rasterio.warp import transform, transform_bounds
from rasterio.windows import Window
from rasterio.features import geometry_mask
from PIL import Image
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

ROOT = Path(os.environ.get('FIRECON_DIR', r'C:\Users\magst\OneDrive\Pictures\Desktop\FIRECON'))
PREFIX = re.compile(r'^Firecon_Westwide_(\d{8})\.tif$', re.I)
MAX_PIXELS = 4_000_000
@asynccontextmanager
async def lifespan(app):
    worker.start()
    try: yield
    finally: await asyncio.to_thread(worker.close)

app = FastAPI(title='Firecon Raster API', version='6.0', lifespan=lifespan)
origins = os.environ.get('FIRECON_ORIGINS', 'https://shaynegeo.github.io,http://localhost:8000,http://127.0.0.1:8000').split(',')
app.add_middleware(CORSMiddleware, allow_origins=[s.strip() for s in origins], allow_methods=['GET','POST'], allow_headers=['*'])
PALETTES = {
 'fire': ['172554','244b8a','3d8297','a1c9a0','f6e8a1','f2a23a','d65335','8f1735'],
 'viridis': ['440154','414487','2a788e','22a884','7ad151','fde725'],
 'magma': ['000004','3b0f70','8c2981','de4968','fe9f6d','fcfdbf'],
 'reverse': ['8f1735','d65335','f2a23a','f6e8a1','a1c9a0','3d8297','244b8a','172554']}

def catalog():
    result = {}
    for p in ROOT.glob('*.tif'):
        m = PREFIX.fullmatch(p.name)
        if m:
            try: d = datetime.strptime(m[1], '%Y%m%d').date().isoformat()
            except ValueError: continue
            result[d] = p
    return result

def published(date):
    m=worker.lookup(date)
    if not m: raise HTTPException(404, 'Date is not published yet; refresh the catalog')
    return m

def source(date):
    m=published(date);return m['path'],m['stamp']

def values(ds, a):
    a = np.ma.asarray(a, dtype='float64').filled(np.nan)
    return a * ds.scales[0] + ds.offsets[0]

@lru_cache(maxsize=128)
def metadata(path, stamp, rev):
    with rio.open(path) as ds:
        if not ds.crs: raise HTTPException(422, 'Raster has no CRS')
        b = transform_bounds(ds.crs, 'EPSG:4326', *ds.bounds, densify_pts=41)
        with rio.open(display.display_path(path,rev)) as view:
            fac = min(1, 512/max(view.width, view.height))
            a = values(ds, view.read(1, out_shape=(max(1,int(view.height*fac)),max(1,int(view.width*fac))), masked=True, resampling=Resampling.nearest))
            display_info=dict(display_width=view.width,display_height=view.height,display_resolution=list(view.res),display_overviews=len(view.overviews(1)))
        v = a[np.isfinite(a)]
        lo, hi = np.percentile(v, [2,98]).tolist() if v.size else (0.,1.)
        if hi <= lo: hi = lo + max(1.,abs(lo)*.01)
        return dict(bounds=list(b), width=ds.width, height=ds.height, crs=str(ds.crs),
                    unit=ds.units[0] or '', description=ds.descriptions[0] or 'Firecon',
                    suggested_min=lo, suggested_max=hi, resolution=list(ds.res),
                    overview_count=len(ds.overviews(1)), tiled=bool(ds.profile.get('tiled')),
                    band=1, dtype=ds.dtypes[0], revision=rev, state="ready", **display_info)

@app.get('/api/catalog')
def get_catalog():
    ready,states,active=worker.snapshot(); dates=sorted(ready)
    return {'dates':dates,'latest':dates[-1] if dates else None,
            'revisions':{d:m['revision'] for d,m in ready.items()},
            'default_style':{'lo':publisher.LO,'hi':publisher.HI,'palette':'fire','prewarm_zoom':publisher.ZOOM},
            'pending_count':sum(d not in ready for d in states),'failed_count':sum(s['state']=='error' for s in states.values()),'active':active}

@app.get('/api/info/{date}')
def info(date:str): return published(date)['metadata']

@app.get('/api/health')
def health():
    c=get_catalog();return {'status':'ok','version':'6.0','raster_count':len(c['dates']),'pending_count':c['pending_count'],'active':c['active']}

@lru_cache(maxsize=768)
def tile_bytes(path, stamp, rev, z, x, y, lo, hi, palette, cache_dynamic=True):
    cached=display.tile_path(rev,z,x,y,lo,hi,palette)
    try: return cached.read_bytes()
    except OSError: pass
    edge=20037508.342789244; span=2*edge/(2**z)
    left=-edge+x*span; top=edge-y*span
    tr=from_bounds(left,top-span,left+span,top,256,256)
    with rio.open(path) as ds:
        with rio.open(display.display_path(path,rev)) as view:
            # Direct windowed reads choose an internal overview automatically.
            win=rio.windows.from_bounds(left,top-span,left+span,top,view.transform)
            # Clip to the raster on the output grid, leaving outside pixels transparent.
            c0=max(0,math.ceil((view.bounds.left-left)/(span/256)-0.5))
            c1=min(256,math.ceil((view.bounds.right-left)/(span/256)-0.5))
            r0=max(0,math.ceil((top-view.bounds.top)/(span/256)-0.5))
            r1=min(256,math.ceil((top-view.bounds.bottom)/(span/256)-0.5))
            a=np.full((256,256),np.nan,dtype='float64')
            if c1>c0 and r1>r0:
                # Boundless read preserves pixel centers at the edge; interior reads avoid the extra VRT.
                if win.col_off>=0 and win.row_off>=0 and win.col_off+win.width<=view.width and win.row_off+win.height<=view.height:
                    a=values(ds,view.read(1,window=win,out_shape=(256,256),masked=True,resampling=Resampling.nearest))
                else:
                    # Use a same-CRS warp for partial edge tiles; no source reprojection.
                    with WarpedVRT(view,crs='EPSG:3857',transform=tr,width=256,height=256,nodata=np.nan,resampling=Resampling.nearest) as vrt:
                        a=values(ds,vrt.read(1,masked=True))
    valid=np.isfinite(a)
    f=np.clip(np.where(valid,(a-lo)/(hi-lo),0),0,1)
    colors=np.array([[int(c[i:i+2],16) for i in (0,2,4)] for c in PALETTES[palette]])
    rgba=np.empty((256,256,4),dtype=np.uint8)
    for i in range(3): rgba[:,:,i]=np.interp(f,np.linspace(0,1,len(colors)),colors[:,i]).astype('uint8')
    rgba[:,:,3]=valid.astype('uint8')*255
    buf=io.BytesIO(); Image.fromarray(rgba,'RGBA').save(buf,format='PNG',compress_level=3)
    data=buf.getvalue()
    if cache_dynamic: display.write_tile(cached,data)
    return data

@app.get('/api/tiles/{date}/{z}/{x}/{y}.png')
def tile(date:str,z:int,x:int,y:int,lo:float=0,hi:float=100,palette:str='fire',rev:str=''):
    if not (0<=z<=19 and 0<=x<2**z and 0<=y<2**z and math.isfinite(lo) and math.isfinite(hi) and hi>lo and palette in PALETTES):
        raise HTTPException(422,'Invalid tile or color range')
    m=published(date);path,stamp,current=m['path'],m['stamp'],m['revision']
    if rev and rev!=current: raise HTTPException(409,'Raster changed; refresh the date')
    data=None
    if lo==publisher.LO and hi==publisher.HI and palette=='fire' and z<=publisher.ZOOM:
        try:data=publisher.permanent_tile(current,z,x,y).read_bytes()
        except OSError:pass
    if data is None:data=tile_bytes(path,stamp,current,z,x,y,lo,hi,palette)
    return Response(data,media_type='image/png',headers={'Cache-Control':'private, max-age=86400' if rev else 'no-cache'})

@app.get('/api/point/{date}')
def point(date:str,lon:float=Query(ge=-180,le=180),lat:float=Query(ge=-85,le=85)):
    path,_=source(date)
    with rio.open(path) as ds:
        xx,yy=transform('EPSG:4326',ds.crs,[lon],[lat]); r,c=ds.index(xx[0],yy[0])
        v=None
        if 0<=r<ds.height and 0<=c<ds.width:
            a=values(ds,ds.read(1,window=Window(c,r,1,1),masked=True))[0,0]
            if np.isfinite(a): v=float(a)
        return {'value':v,'unit':ds.units[0] or '', 'date':date}

@app.get('/api/stats/{date}')
def stats(date:str,west:float,south:float,east:float,north:float):
    if not (-180<=west<east<=180 and -85<=south<north<=85): raise HTTPException(422,'Invalid bounds')
    path,_=source(date)
    # Densify geographic edges before reprojection; avoid treating a projected rectangle as the selection.
    xs=np.r_[np.linspace(west,east,65),np.full(64,east),np.linspace(east,west,65)[1:],np.full(64,west)]
    ys=np.r_[np.full(65,south),np.linspace(south,north,65)[1:],np.full(64,north),np.linspace(north,south,65)[1:]]
    with rio.open(path) as ds:
        xx,yy=transform('EPSG:4326',ds.crs,xs.tolist(),ys.tolist())
        if not np.all(np.isfinite(xx)) or not np.all(np.isfinite(yy)): raise HTTPException(422,'Invalid projected bounds')
        coords=list(zip(xx,yy)); poly={'type':'Polygon','coordinates':[coords+[coords[0]]]}
        pixels=[(~ds.transform)*(a,b) for a,b in coords]
        c0=max(0,math.floor(min(p[0] for p in pixels))); c1=min(ds.width,math.ceil(max(p[0] for p in pixels)))
        r0=max(0,math.floor(min(p[1] for p in pixels))); r1=min(ds.height,math.ceil(max(p[1] for p in pixels)))
        if c1<=c0 or r1<=r0: return {'date':date,'count':0,'sampled':False}
        w,h=c1-c0,r1-r0; win=Window(c0,r0,w,h)
        factor=max(1,math.sqrt(w*h/MAX_PIXELS)); ow=max(1,int(w/factor)); oh=max(1,int(h/factor))
        a=values(ds,ds.read(1,window=win,out_shape=(oh,ow),masked=True,resampling=Resampling.nearest))
        tr=ds.window_transform(win)*Affine.scale(w/ow,h/oh)
        inside=geometry_mask([poly],out_shape=(oh,ow),transform=tr,invert=True)
        v=a[inside & np.isfinite(a)]; selected=int(inside.sum())
        result={'date':date,'count':int(v.size),'selected_cells':selected,'sampled':factor>1,'sample_spacing_factor':factor,'unit':ds.units[0] or ''}
        if not v.size: return result
        p=np.percentile(v,[5,25,50,75,95]); hist,edges=np.histogram(v,bins=24)
        result.update(min=float(v.min()),max=float(v.max()),mean=float(v.mean()),std=float(v.std()),median=float(p[2]),p05=float(p[0]),p25=float(p[1]),p75=float(p[3]),p95=float(p[4]),valid_percent=100*v.size/selected,histogram={'counts':hist.tolist(),'edges':edges.tolist()})
        return result

analysis_tools.install(app,published,values)

worker=publisher.Publisher(catalog,metadata,tile_bytes)
temporal.install(app,lambda:worker.snapshot(),published,values)

# Also serve the same frontend directly, for local/private same-origin access.
app.mount('/',StaticFiles(directory=Path(__file__).resolve().parents[1]/'docs',html=True),name='viewer')
