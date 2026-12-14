"""Controlled test fixtures only; no data shipped with application."""
import os,tempfile,time,io
from pathlib import Path
import numpy as np
import rasterio as rio
from rasterio.transform import from_bounds
from fastapi.testclient import TestClient
from pyproj import Transformer
from PIL import Image

def wait(c,pred):
    for _ in range(400):
        v=c.get('/api/catalog').json()
        if pred(v):return v
        time.sleep(.05)
    raise AssertionError(v)

def main():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td);os.environ.update(FIRECON_DIR=td,FIRECON_CACHE=str(root/'cache'),FIRECON_DISPLAY_MAX_DIM='1024',FIRECON_PREWARM_ZOOM='3',FIRECON_SCAN_SECONDS='.1',FIRECON_SETTLE_SECONDS='.2')
        def make(d,add=0):
            p=root/f'Firecon_Westwide_{d}.tif';tmp=p.with_suffix('.partial')
            a=np.full((100,100),20+add,dtype='int16');a[:,50:]=40+add;a[:10,:10]=-9999
            with rio.open(tmp,'w',driver='GTiff',width=100,height=100,count=1,dtype='int16',crs='EPSG:32613',transform=from_bounds(500000,4400000,503000,4403000,100,100),nodata=-9999) as ds:
                ds.write(a,1);ds.scales=(2,);ds.offsets=(3,);ds.set_band_unit(1,'index')
            tmp.replace(p);return p
        old=make('20261028');p=make('20261029');d='2026-10-29';d2='2026-10-30'
        import app,display,publisher
        inv=Transformer.from_crs(32613,4326,always_xy=True)
        ll=lambda x,y:list(inv.transform(x,y))
        polygon=[ll(500300,4400300),ll(502700,4400300),ll(502700,4402700),ll(500300,4402700)]
        with TestClient(app.app) as c:
            v=wait(c,lambda v:v['dates']==['2026-10-28',d]);rev=v['revisions'][d];assert c.get('/api/info/2026-10-28').status_code==200
            def analyze(mode,coords,threshold=70):
                r=c.post(f'/api/analysis/{d}/{mode}',json={'coordinates':coords,'revision':rev,'threshold':threshold});assert r.status_code==200,r.text;return r.json()
            s=analyze('region',polygon);assert not s['sampled'] and abs(s['mean']-63)<.1 and abs(s['above_threshold_percent']-50)<.1,s
            assert s['count']==6400 and 5.7<s['area_km2']<5.9,s
            assert s['min']==43 and s['max']==83 and len(s['histogram']['counts'])==24
            triangle=analyze('region',[ll(500300,4400300),ll(501500,4400300),ll(500300,4401500)]);assert triangle['mean']==43 and triangle['count']<s['count']
            points=analyze('points',[ll(500600,4401500),ll(502400,4401500),ll(500100,4402900),ll(499000,4400000)]);assert [x['value'] for x in points['samples']]==[43,83,None,None],points
            line=analyze('line',[ll(500300,4401500),ll(502700,4401500)]);assert 2.39<line['length_km']<2.42 and line['min']==43 and line['max']==83,line
            lon,lat=ll(501500,4401500);q=dict(lon=lon,lat=lat,side_km=1.2,rev=rev)
            plan=c.get(f'/api/square/{d}',params=q).json();assert plan['width']==plan['height']==40 and plan['downloadable'],plan
            r=c.get(f'/api/download/{d}.tif',params=q);assert r.status_code==200,r.text
            with rio.MemoryFile(r.content) as mem, mem.open() as ds:
                assert ds.width==ds.height==40 and abs(ds.bounds.right-ds.bounds.left-1200)<1e-6 and abs(ds.bounds.top-ds.bounds.bottom-1200)<1e-6
                assert set(np.unique(ds.read(1)))=={43.,83.};assert ds.units[0]=='index' and ds.scales==(1.,)
            q2=dict(lon=ll(500150,4402850)[0],lat=ll(500150,4402850)[1],side_km=.6,rev=rev)
            r=c.get(f'/api/download/{d}.tif',params=q2);assert r.status_code==200
            with rio.MemoryFile(r.content) as mem,mem.open() as ds:assert np.isnan(ds.read(1)).any() and np.isfinite(ds.read(1)).any()
            assert c.get(f'/api/download/{d}.tif',params={**q,'side_km':500}).status_code==422
            assert c.post(f'/api/analysis/{d}/region',json={'coordinates':polygon,'revision':'bad','threshold':70}).status_code==409
            assert c.post(f'/api/analysis/{d}/region',json={'coordinates':[polygon[i] for i in [0,2,1,3]],'revision':rev}).status_code==422
            assert c.get('/').status_code==200 and c.get('/app.js').status_code==200
            # Remote frontend POST preflight.
            cors=c.options(f'/api/analysis/{d}/region',headers={'Origin':'https://shaynegeo.github.io','Access-Control-Request-Method':'POST','Access-Control-Request-Headers':'content-type'});assert cors.status_code==200
            # New source adds a date while prior dates stay available.
            p2=make('20261030',5);assert c.get('/api/info/'+d).status_code==200;v2=wait(c,lambda v:v['dates']==['2026-10-28',d,d2]);assert c.get('/api/info/'+d).status_code==200;assert v2['latest']==d2;assert v2['revisions'][d]==rev
            assert c.get('/api/point/'+d2,params={'lon':ll(500600,4401500)[0],'lat':ll(500600,4401500)[1]}).json()['value']==53
        # Persistent manifest restored without preparing again.
        original=display.build
        def no_build(*a):raise AssertionError('Unexpected rebuild')
        display.build=no_build;app.worker=publisher.Publisher(app.catalog,app.metadata,app.tile_bytes)
        with TestClient(app.app) as c:assert c.get('/api/catalog').json()['dates']==['2026-10-28',d,d2];assert c.get('/api/info/'+d).status_code==200
        display.build=original
        print('PASS: multiple dates, incremental publication, restart, polygon/triangle, scaled values, point and transect, NoData, square size/projection/values, export cap, stale revision, invalid polygon, CORS and static files.')
if __name__=='__main__':main()
