"""Temporal analytics from published sources; maps use aligned display-grid samples."""
import hashlib, json, math, threading, io
from collections import OrderedDict
from datetime import date, timedelta
from typing import Literal
import numpy as np
import rasterio as rio
from rasterio.vrt import WarpedVRT
from rasterio.transform import from_bounds
from rasterio.enums import Resampling
from PIL import Image
from fastapi import HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
import display, analysis_tools as tools

MAX_MAP_DATES=90
MAX_SERIES_DATES=366
MODES=('change','mean','std','persistence','rolling7','rolling14','rolling30')
COLORS={'change':['2166ac','67a9cf','d1e5f0','f7f7f7','fddbc7','ef8a62','b2182b'],
        'mean':['172554','244b8a','3d8297','a1c9a0','f6e8a1','f2a23a','d65335','8f1735'],
        'std':['10172b','4b3a88','ad4c9f','f29a66','fff1ba'],
        'persistence':['132b4e','315f8d','6ab6ad','e7e5a1','f9b65c','b62a38']}

class Period(BaseModel):
    start:date
    end:date
class MapSpec(Period):
    mode:Literal['change','mean','std','persistence','rolling7','rolling14','rolling30']
    threshold:float=70
    min_coverage:float=Field(default=50,ge=0,le=100)
    lo:float=0
    hi:float=100
class SeriesSpec(Period):
    mode:Literal['region','line','points']
    coordinates:list[tuple[float,float]]=Field(min_length=1,max_length=500)
    threshold:float=70

def fail(message,status=422):raise HTTPException(status,message)

def dates_for(body,ready,limit,mode=None):
    start,end=body.start,body.end
    if mode and mode.startswith('rolling'):start=end-timedelta(days=int(mode[7:])-1)
    if start>end:fail('Start date must not follow end date')
    a,b=start.isoformat(),end.isoformat()
    if mode=='change':
        if a==b or a not in ready or b not in ready:fail('Change requires two distinct published endpoint dates')
        dates=[a,b]
    else:dates=[d for d in sorted(ready) if a<=d<=b]
    if not dates:fail('No published dates in this period')
    if len(dates)>limit:fail(f'Select at most {limit} published dates for this analysis')
    if mode=='std' and len(dates)<2:fail('Variability requires at least two published dates')
    return dates,a,b

def aligned(m,z,x,y,values):
    edge=20037508.342789244;span=2*edge/(2**z);left=-edge+x*span;top=edge-y*span
    tr=from_bounds(left,top-span,left+span,top,256,256)
    with rio.open(m['path']) as src, rio.open(display.display_path(m['path'],m['revision'])) as view:
        if left>=view.bounds.right or left+span<=view.bounds.left or top<=view.bounds.bottom or top-span>=view.bounds.top:return np.full((256,256),np.nan)
        win=rio.windows.from_bounds(left,top-span,left+span,top,view.transform)
        if win.col_off>=0 and win.row_off>=0 and win.col_off+win.width<=view.width and win.row_off+win.height<=view.height:
            return values(src,view.read(1,window=win,out_shape=(256,256),masked=True,resampling=Resampling.nearest))
        with WarpedVRT(view,crs='EPSG:3857',transform=tr,width=256,height=256,nodata=np.nan,resampling=Resampling.nearest) as vrt:
            return values(src,vrt.read(1,masked=True))

def aggregate(arrays,mode,threshold,coverage,n):
    if mode=='change':
        a,b=arrays;return np.where(np.isfinite(a)&np.isfinite(b),b-a,np.nan)
    count=np.zeros((256,256),dtype='int32');mean=np.zeros_like(count,dtype='float64');m2=mean.copy();hits=count.copy()
    for a in arrays:
        valid=np.isfinite(a);count+=valid;delta=np.where(valid,a-mean,0)
        mean+=np.divide(delta,count,out=np.zeros_like(mean),where=count>0)
        if mode=='std':m2+=delta*np.where(valid,a-mean,0)
        if mode=='persistence':hits+=valid&(a>=threshold)
    minimum=max(2 if mode=='std' else 1,math.ceil(coverage*n/100))
    if mode=='std':result=np.sqrt(np.maximum(0,np.divide(m2,count,out=np.zeros_like(mean),where=count>0)))
    elif mode=='persistence':result=np.divide(100.*hits,count,out=np.zeros_like(mean),where=count>0)
    else:result=mean
    return np.where(count>=minimum,result,np.nan)

def png(a,lo,hi,colors):
    valid=np.isfinite(a);f=np.clip(np.where(valid,(a-lo)/(hi-lo),0),0,1)
    rgb=np.array([[int(c[i:i+2],16) for i in (0,2,4)] for c in colors]);rgba=np.zeros((256,256,4),dtype='uint8')
    for i in range(3):rgba[:,:,i]=np.interp(f,np.linspace(0,1,len(rgb)),rgb[:,i]).astype('uint8')
    rgba[:,:,3]=valid*255;buf=io.BytesIO();Image.fromarray(rgba,'RGBA').save(buf,format='PNG',compress_level=3);return buf.getvalue()

def install(app,snapshot,published,values):
    jobs=OrderedDict();lock=threading.Lock();tile_slots=threading.BoundedSemaphore(3);series_slots=threading.BoundedSemaphore(1)
    def current(records):
        for d,m in records:
            if published(d)['revision']!=m['revision']:fail('A source changed; apply the temporal analysis again',409)
    def records_for(body,limit,mode=None):
        ready=snapshot()[0];dates,a,b=dates_for(body,ready,limit,mode);records=[(d,ready[d]) for d in dates]
        units={m['metadata']['unit'] for _,m in records}
        if len(units)>1:fail('Source band units differ; temporal comparison is not valid')
        return records,a,b
    @app.post('/api/temporal/map')
    def register(body:MapSpec):
        if not all(math.isfinite(v) for v in (body.lo,body.hi,body.threshold,body.min_coverage)) or body.hi<=body.lo:fail('Invalid threshold, coverage or display range')
        records,a,b=records_for(body,MAX_MAP_DATES,body.mode);current(records)
        key=hashlib.sha256(json.dumps(['temporal-v1',body.model_dump(mode='json'),[(d,m['revision']) for d,m in records]],sort_keys=True).encode()).hexdigest()[:32]
        bounds=[m['metadata']['bounds'] for _,m in records];union=[min(v[0] for v in bounds),min(v[1] for v in bounds),max(v[2] for v in bounds),max(v[3] for v in bounds)]
        pal=COLORS.get(body.mode,COLORS['mean']);result=dict(key=key,mode=body.mode,start=a,end=b,dates=[d for d,_ in records],count=len(records),calendar_days=(date.fromisoformat(b)-date.fromisoformat(a)).days+1,bounds=union,colors=['#'+c for c in pal],lo=body.lo,hi=body.hi,threshold=body.threshold,min_coverage=body.min_coverage,unit='%' if body.mode=='persistence' else records[0][1]['metadata']['unit'],revisions={d:m['revision'] for d,m in records})
        with lock:
            jobs[key]=(body,records,result);jobs.move_to_end(key)
            while len(jobs)>128:jobs.popitem(last=False)
        return result
    @app.get('/api/temporal/tiles/{key}/{z}/{x}/{y}.png')
    def tile(key:str,z:int,x:int,y:int):
        if not(0<=z<=19 and 0<=x<2**z and 0<=y<2**z):fail('Invalid tile')
        with lock:job=jobs.get(key)
        if not job:fail('Temporal layer expired; apply it again',404)
        body,records,result=job;current(records)
        p=display.tile_path('temporal_'+key,z,x,y,body.lo,body.hi,body.mode)
        try:data=p.read_bytes()
        except OSError:
            with tile_slots:
                try:data=p.read_bytes()
                except OSError:
                    arrays=(aligned(m,z,x,y,values) for _,m in records)
                    a=aggregate(arrays,body.mode,body.threshold,body.min_coverage,len(records));current(records)
                    data=png(a,body.lo,body.hi,COLORS.get(body.mode,COLORS['mean']));display.write_tile(p,data)
        return Response(data,media_type='image/png',headers={'Cache-Control':'private, max-age=86400'})
    @app.post('/api/temporal/series')
    def series(body:SeriesSpec):
        if not math.isfinite(body.threshold):fail('Threshold must be finite')
        coords=tools.checked(body.coordinates);records,a,b=records_for(body,MAX_SERIES_DATES)
        # Single series worker to protect native raster IO. Results return in chunks controlled by client.
        if not series_slots.acquire(blocking=False):fail('Another time-series batch is running; retry shortly',429)
        try:
            result=[]
            for d,m in records:
                current([(d,m)])
                with rio.open(m['path']) as ds:
                    if body.mode=='region':r=tools.region(ds,coords,body.threshold,values)
                    elif body.mode=='line':r=tools.profile(ds,coords,body.threshold,values)
                    else:
                        v=np.array([x for x in tools.read_points(ds,coords,values) if x is not None]);r=tools.summarize(v,body.threshold);r.update(valid_percent=100*len(v)/len(coords),sampled=False)
                current([(d,m)])
                result.append(dict(date=d,revision=m['revision'],**{k:r.get(k) for k in ('mean','median','min','max','std','p05','p10','p25','p75','p90','p95','above_threshold_percent','count','valid_percent','sampled')}))
            return dict(start=a,end=b,threshold=body.threshold,unit=records[0][1]['metadata']['unit'],mode=body.mode,rows=result)
        finally:series_slots.release()
