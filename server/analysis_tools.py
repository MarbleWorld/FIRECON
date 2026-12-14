"""Original-raster spatial analysis and a separate metric-square GeoTIFF export."""
import math
import numpy as np
import rasterio as rio
from rasterio.features import geometry_mask
from rasterio.windows import Window
from rasterio.transform import Affine, from_bounds
from rasterio.vrt import WarpedVRT
from rasterio.enums import Resampling
from rasterio.io import MemoryFile
from pyproj import Geod, CRS, Transformer
from shapely.geometry import Polygon
from fastapi import HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

GEOD=Geod(ellps='WGS84')
MAX_ANALYSIS=4_000_000
MAX_EXPORT=16_000_000
MAX_PROFILE=1000

class Shape(BaseModel):
    coordinates:list[tuple[float,float]]=Field(min_length=1,max_length=500)
    threshold:float=70
    revision:str


def fail(msg): raise HTTPException(422,msg)
def checked(coords):
    if any(not (math.isfinite(x) and math.isfinite(y) and -180<=x<=180 and -85<=y<=85) for x,y in coords):fail('Invalid longitude or latitude')
    if max(x for x,y in coords)-min(x for x,y in coords)>180:fail('Selections crossing the antimeridian are not supported')
    return coords


def densify(coords):
    # Straight map edges in Web Mercator, densified before source reprojection.
    f=Transformer.from_crs(4326,3857,always_xy=True); inv=Transformer.from_crs(3857,4326,always_xy=True)
    x,y=f.transform(*zip(*coords)); out=[]
    for a,b,c,d in zip(x[:-1],y[:-1],x[1:],y[1:]):
        n=max(1,min(256,math.ceil(math.hypot(c-a,d-b)/2000)))
        out.extend((a+(c-a)*i/n,b+(d-b)*i/n) for i in range(n))
    out.append((x[-1],y[-1]));lon,lat=inv.transform(*zip(*out));return list(zip(lon,lat))


def resolution_m(ds,lon,lat):
    f=Transformer.from_crs(4326,ds.crs,always_xy=True); inv=Transformer.from_crs(ds.crs,4326,always_xy=True)
    x,y=f.transform(lon,lat); c,r=(~ds.transform)*(x,y)
    pts=[ds.transform*(c,r),ds.transform*(c+1,r),ds.transform*(c,r+1)]
    a,b=inv.transform(*zip(*pts)); dx=GEOD.inv(a[0],b[0],a[1],b[1])[2];dy=GEOD.inv(a[0],b[0],a[2],b[2])[2]
    if not all(math.isfinite(v) and v>0 for v in (dx,dy)):fail('Cannot determine local source pixel size')
    return math.sqrt(dx*dy)


def summarize(v,threshold):
    if not math.isfinite(threshold):fail('Threshold must be finite')
    if not len(v):return {'count':0,'threshold':threshold}
    p=np.percentile(v,[5,10,25,50,75,90,95]);hist,edges=np.histogram(v,bins=24)
    return dict(count=int(v.size),min=float(v.min()),max=float(v.max()),mean=float(v.mean()),std=float(v.std()),
        median=float(p[3]),p05=float(p[0]),p10=float(p[1]),p25=float(p[2]),p75=float(p[4]),p90=float(p[5]),p95=float(p[6]),
        iqr=float(p[4]-p[2]),range=float(v.max()-v.min()),threshold=threshold,above_threshold_percent=float(100*np.mean(v>=threshold)),
        histogram={'counts':hist.tolist(),'edges':edges.tolist()})


def region(ds,coords,threshold,values):
    if len(coords)<3:fail('Draw a polygon with at least three vertices')
    if coords[0]!=coords[-1]:coords=coords+[coords[0]]
    if not Polygon(coords).is_valid or Polygon(coords).area<=0:fail('Polygon must be non-intersecting with nonzero area')
    ring=densify(coords); lon,lat=zip(*ring); area,perim=GEOD.polygon_area_perimeter(lon,lat)
    trans=Transformer.from_crs(4326,ds.crs,always_xy=True); x,y=trans.transform(lon,lat)
    if not np.isfinite(x).all() or not np.isfinite(y).all():fail('Invalid projected selection')
    poly={'type':'Polygon','coordinates':[list(zip(x,y))]}
    px=[(~ds.transform)*(a,b) for a,b in zip(x,y)]
    c0=max(0,math.floor(min(p[0] for p in px)));c1=min(ds.width,math.ceil(max(p[0] for p in px)))
    r0=max(0,math.floor(min(p[1] for p in px)));r1=min(ds.height,math.ceil(max(p[1] for p in px)))
    result=dict(mode='region',area_km2=abs(area)/1e6,perimeter_km=perim/1000,count=0,selected_cells=0,sampled=False,threshold=threshold)
    if c1<=c0 or r1<=r0:return result
    w,h=c1-c0,r1-r0; win=Window(c0,r0,w,h);factor=max(1,math.sqrt(w*h/MAX_ANALYSIS));ow=max(1,int(w/factor));oh=max(1,int(h/factor))
    a=values(ds,ds.read(1,window=win,out_shape=(oh,ow),masked=True,resampling=Resampling.nearest));tr=ds.window_transform(win)*Affine.scale(w/ow,h/oh)
    mask=geometry_mask([poly],out_shape=(oh,ow),transform=tr,invert=True);valid=mask & np.isfinite(a);v=a[valid];selected=int(mask.sum())
    result.update(summarize(v,threshold),selected_cells=selected,sampled=(ow!=w or oh!=h),sample_spacing_factor=factor,valid_percent=100*len(v)/selected if selected else None)
    if len(v):
        inv=Transformer.from_crs(ds.crs,4326,always_xy=True)
        # Locate representative min/max sampled grid centers without sorting the array.
        for label,idx in [('minimum_location',np.argmin(np.where(valid,a,np.inf))),('maximum_location',np.argmax(np.where(valid,a,-np.inf)))]:
            r,c=np.unravel_index(idx,a.shape);xx,yy=tr*(c+.5,r+.5);ll=inv.transform(xx,yy);result[label]=list(ll)
    return result


def read_points(ds,coords,values):
    f=Transformer.from_crs(4326,ds.crs,always_xy=True);x,y=f.transform(*zip(*coords));out=[]
    for a,b in zip(x,y):
        v=None
        if math.isfinite(a) and math.isfinite(b):
            r,c=ds.index(a,b)
            if 0<=r<ds.height and 0<=c<ds.width:
                val=values(ds,ds.read(1,window=Window(c,r,1,1),masked=True))[0,0]
                if np.isfinite(val):v=float(val)
        out.append(v)
    return out


def profile(ds,coords,threshold,values):
    if len(coords)<2:fail('Draw a line with at least two vertices')
    # Follow the displayed Mercator line, then sample at evenly spaced geodesic distances.
    ring=densify(coords); segments=[]; total=0
    for (x,y),(a,b) in zip(ring[:-1],ring[1:]):
        az,_,dist=GEOD.inv(x,y,a,b)
        if dist>0:segments.append((total,total+dist,x,y,az));total+=dist
    if total<=0:fail('Line has zero length')
    native=resolution_m(ds,*coords[len(coords)//2]);n=min(MAX_PROFILE,max(2,math.ceil(total/native)+1));distances=np.linspace(0,total,n);points=[];i=0
    for d in distances:
        while i<len(segments)-1 and d>segments[i][1]:i+=1
        start,end,x,y,az=segments[i];a,b,_=GEOD.fwd(x,y,az,float(d-start));points.append((a,b))
    vals=read_points(ds,points,values);v=np.array([a for a in vals if a is not None]);result=summarize(v,threshold)
    result.update(mode='line',length_km=total/1000,spacing_m=total/(n-1),requested_samples=n,valid_percent=100*len(v)/n,sampled=True,
                  samples=[dict(distance_km=float(d/1000),lon=x,lat=y,value=a) for d,(x,y),a in zip(distances,points,vals)])
    return result


def square_plan(ds,lon,lat,side_km):
    checked([(lon,lat)])
    if not math.isfinite(side_km) or not .01<=side_km<=500:fail('Square side must be between 0.01 and 500 km')
    crs=CRS.from_proj4(f'+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m +no_defs');inv=Transformer.from_crs(crs,4326,always_xy=True)
    h=side_km*500;size=side_km*1000;res=resolution_m(ds,lon,lat);n=max(1,round(size/res));
    ring=[]
    corners=[(-h,-h),(h,-h),(h,h),(-h,h),(-h,-h)]
    for (a,b),(c,d) in zip(corners[:-1],corners[1:]):
        for i in range(32):ring.append(inv.transform(a+(c-a)*i/32,b+(d-b)*i/32))
    ring.append(ring[0]);return crs,n,ring,from_bounds(-h,-h,h,h,n,n),size/n


def install(app,published,values):
    def get(date,rev):
        m=published(date)
        if m['revision']!=rev:raise HTTPException(409,'Current raster changed; refresh the viewer')
        return m
    @app.post('/api/analysis/{date}/{mode}')
    def analyze(date:str,mode:str,body:Shape):
        m=get(date,body.revision);coords=checked(body.coordinates)
        if not math.isfinite(body.threshold):fail('Threshold must be finite')
        with rio.open(m['path']) as ds:
            if mode=='region':result=region(ds,coords,body.threshold,values)
            elif mode=='line':result=profile(ds,coords,body.threshold,values)
            elif mode=='points':
                vals=read_points(ds,coords,values);v=np.array([a for a in vals if a is not None]);result=summarize(v,body.threshold);result.update(mode='points',requested_samples=len(coords),valid_percent=100*len(v)/len(coords),samples=[dict(lon=x,lat=y,value=a) for (x,y),a in zip(coords,vals)])
            else:raise HTTPException(404,'Unknown analysis mode')
            result.update(date=date,revision=body.revision,unit=ds.units[0] or '',coordinates=coords)
        get(date,body.revision);return result
    @app.get('/api/square/{date}')
    def preview(date:str,rev:str,lon:float,lat:float,side_km:float):
        m=get(date,rev)
        with rio.open(m['path']) as ds:
            crs,n,ring,tr,res=square_plan(ds,lon,lat,side_km)
        get(date,rev);return dict(coordinates=ring,width=n,height=n,resolution_m=res,side_km=side_km,downloadable=n*n<=MAX_EXPORT,max_pixels=MAX_EXPORT)
    @app.get('/api/download/{date}.tif')
    def download(date:str,rev:str,lon:float,lat:float,side_km:float):
        m=get(date,rev)
        with rio.open(m['path']) as ds:
            crs,n,ring,tr,res=square_plan(ds,lon,lat,side_km)
            if n*n>MAX_EXPORT:fail('Square exceeds 16 million output pixels; choose a smaller square')
            with WarpedVRT(ds,crs=crs.to_wkt(),transform=tr,width=n,height=n,dtype='float64',nodata=np.nan,resampling=Resampling.nearest,warp_mem_limit=64) as vrt, MemoryFile() as mem:
                with mem.open(driver='GTiff',width=n,height=n,count=1,dtype='float64',crs=crs.to_wkt(),transform=tr,nodata=np.nan,compress='DEFLATE',predictor=3,tiled=True,blockxsize=256,blockysize=256) as out:
                    for _,win in out.block_windows(1):
                        a=values(ds,vrt.read(1,window=win,masked=True));a[~np.isfinite(a)]=np.nan;out.write(a,1,window=win)
                    out.set_band_description(1,ds.descriptions[0] or 'Firecon');out.set_band_unit(1,ds.units[0] or '');out.update_tags(source_date=date,source_revision=rev,resampling='nearest',square_side_km=side_km,source_scale_offset_applied='true')
                data=mem.read()
        get(date,rev);return Response(data,media_type='image/tiff',headers={'Content-Disposition':f'attachment; filename="Firecon_{date}_square.tif"','Cache-Control':'no-store'})
