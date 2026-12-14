"""Persistent Web Mercator display pyramids. Originals are never modified."""
import hashlib, os, math, threading, time, logging
from pathlib import Path
import numpy as np
import rasterio as rio
from rasterio.vrt import WarpedVRT
from rasterio.enums import Resampling
from rasterio.warp import calculate_default_transform
from rasterio.transform import Affine
from rasterio.shutil import copy

CACHE = Path(os.getenv('FIRECON_CACHE', str(Path(__file__).resolve().parent / '.firecon_cache')))
MAX_DIM = max(1024, int(os.getenv('FIRECON_DISPLAY_MAX_DIM', '16384')))
TILE_BUDGET = max(64, int(os.getenv('FIRECON_TILE_CACHE_MB', '1024'))) * 1024**2
VERSION = '2.1'
LOCK = threading.RLock()
log = logging.getLogger('uvicorn.error')


def revision(path, stamp):
    p = Path(path)
    # Include external masks/overviews and metadata sidecars when present.
    sidecars = []
    for suffix in ('.msk', '.aux.xml', '.ovr'):
        s = Path(str(p)+suffix)
        try: st=s.stat(); sidecars.append((suffix,st.st_mtime_ns,st.st_size))
        except FileNotFoundError: pass
    return hashlib.sha256(repr((VERSION, str(p.resolve()), stamp, p.stat().st_size, sidecars, MAX_DIM)).encode()).hexdigest()[:24]


def display_path(path, rev):
    return CACHE / 'display' / (Path(path).stem+'_'+rev+'.tif')


def build(path, stamp, rev):
    dest = display_path(path, rev)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix('.partial.tif')
    tmp.unlink(missing_ok=True)
    try:
        log.info('Preparing optimized display: %s', Path(path).name)
        with rio.Env(GDAL_NUM_THREADS='2', GDAL_CACHEMAX=128*1024*1024):
            with rio.open(path) as ds:
                if not ds.crs: raise ValueError('Raster has no CRS')
                tr,w,h = calculate_default_transform(ds.crs, 'EPSG:3857', ds.width,ds.height,*ds.bounds)
                factor=max(1, max(w,h)/MAX_DIM)
                nw,nh=max(1,math.ceil(w/factor)),max(1,math.ceil(h/factor))
                tr=tr*Affine.scale(w/nw,h/nh)
                # Materialize one band only; preserve raw values. Source scale/offset applied at tile read.
                with WarpedVRT(ds,crs='EPSG:3857',transform=tr,width=nw,height=nh,
                               dtype='float32',nodata=np.nan,resampling=Resampling.nearest,
                               warp_mem_limit=128) as vrt:
                    # A tiled staging TIFF avoids a separate source reprojection for every overview.
                    stage=dest.with_suffix('.stage.tif')
                    stage.unlink(missing_ok=True)
                    profile=dict(driver='GTiff',width=nw,height=nh,count=1,dtype='float32',crs=vrt.crs,
                                 transform=vrt.transform,nodata=np.nan,tiled=True,blockxsize=512,blockysize=512,
                                 compress='DEFLATE',predictor=3,BIGTIFF='IF_SAFER')
                    try:
                        with rio.open(stage,'w',**profile) as out:
                            for _,win in out.block_windows(1):
                                a=vrt.read(1,window=win,masked=True).filled(np.nan)
                                out.write(a,1,window=win)
                        copy(stage,tmp,driver='COG',COMPRESS='DEFLATE',PREDICTOR='FLOATING_POINT',BLOCKSIZE=512,
                             OVERVIEW_RESAMPLING='NEAREST',BIGTIFF='IF_SAFER',NUM_THREADS='2')
                    finally: stage.unlink(missing_ok=True)
        if revision(path, Path(path).stat().st_mtime_ns)!=rev:
            raise RuntimeError('Source changed during preparation; refresh to prepare new revision')
        tmp.replace(dest)
        log.info('Display ready: %s (%s x %s)',dest.name,nw,nh)
    finally: tmp.unlink(missing_ok=True)


def tile_path(rev, z,x,y,lo,hi,palette):
    key=hashlib.sha256(repr((lo,hi,palette)).encode()).hexdigest()[:16]
    return CACHE/'tiles'/rev/key/str(z)/str(x)/(str(y)+'.png')

LAST_PRUNE=0

def write_tile(p, data):
    global LAST_PRUNE
    try:
        p.parent.mkdir(parents=True,exist_ok=True)
        tmp=p.with_name(p.name+'.'+str(threading.get_ident())+'.tmp')
        try: tmp.write_bytes(data); tmp.replace(p)
        finally: tmp.unlink(missing_ok=True)
        # Periodic bounded disk cache; display pyramids are retained separately.
        now=time.monotonic()
        with LOCK:
            if now-LAST_PRUNE<60: return
            LAST_PRUNE=now
            entries=[]; total=0
            for f in (CACHE/'tiles').rglob('*.png'):
                try: st=f.stat(); total+=st.st_size; entries.append((st.st_mtime,st.st_size,f))
                except OSError: pass
            if total>TILE_BUDGET:
                for _,size,f in sorted(entries):
                    try: f.unlink(); total-=size
                    except OSError: pass
                    if total<=TILE_BUDGET*.85: break
    except OSError: log.warning('Tile disk cache unavailable',exc_info=True)
