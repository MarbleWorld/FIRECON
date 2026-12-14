"""Controlled temporal regression tests. No fixture data are shipped."""
import os,tempfile,io,time
from pathlib import Path
import numpy as np
import rasterio as rio
from rasterio.transform import from_bounds
from fastapi.testclient import TestClient
from PIL import Image
from pyproj import Transformer
from test_v5 import wait

def main():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td);os.environ.update(FIRECON_DIR=td,FIRECON_CACHE=str(root/'cache'),FIRECON_DISPLAY_MAX_DIM='1024',FIRECON_PREWARM_ZOOM='3',FIRECON_SCAN_SECONDS='.1',FIRECON_SETTLE_SECONDS='.1')
        for day,offset in [('20261027',0),('20261029',10),('20261102',20)]:
            a=np.full((100,100),20+offset,dtype='int16');a[:,50:]=40+offset;a[:10,:10]=-9999
            if offset==10:a[40:60,40:60]=-9999
            p=root/f'Firecon_Westwide_{day}.tif'
            with rio.open(p,'w',driver='GTiff',width=100,height=100,count=1,dtype='int16',crs='EPSG:32613',transform=from_bounds(500000,4400000,503000,4403000,100,100),nodata=-9999) as ds:
                ds.write(a,1);ds.scales=(2,);ds.offsets=(3,);ds.set_band_unit(1,'index')
        import app,temporal,publisher
        from publisher import coords
        inv=Transformer.from_crs(32613,4326,always_xy=True);ll=lambda x,y:list(inv.transform(x,y))
        point=ll(500600,4401500);polygon=[ll(500300,4400300),ll(502700,4400300),ll(502700,4402700),ll(500300,4402700)]
        d0,d1,d2='2026-10-27','2026-10-29','2026-11-02'
        # Verify per-cell numerical kernels, missing values, and coverage explicitly.
        a=np.full((256,256),43.);b=np.full_like(a,63.);c=np.full_like(a,83.);b[0,0]=np.nan;c[0,1]=np.nan;b[0,1]=np.nan;a[0,2]=np.nan;b[0,2]=np.nan;c[0,2]=np.nan
        assert temporal.aggregate(iter([a,b,c]),'mean',70,50,3)[0,0]==63
        assert np.isnan(temporal.aggregate(iter([a,b,c]),'mean',70,50,3)[0,1:3]).all()
        assert abs(temporal.aggregate(iter([a,b,c]),'std',70,50,3)[1,1]-np.std([43,63,83]))<1e-8
        assert abs(temporal.aggregate(iter([a,b,c]),'persistence',70,50,3)[1,1]-100/3)<1e-8
        assert temporal.aggregate(iter([a,c]),'change',70,50,2)[1,1]==40
        with TestClient(app.app) as client:
            catalog=wait(client,lambda v:v['dates']==[d0,d1,d2]);assert client.get('/api/health').json()['version']=='6.0'
            def post(mode,**kwargs):
                body=dict(start=d0,end=d2,mode=mode,lo=0,hi=100,threshold=70,min_coverage=50);body.update(kwargs)
                r=client.post('/api/temporal/map',json=body);assert r.status_code==200,r.text;return r.json(),body
            z=14;x,y=coords(*point,z)
            def check_tile(job,value):
                r=client.get(f"/api/temporal/tiles/{job['key']}/{z}/{x}/{y}.png");assert r.status_code==200,r.text
                arr=np.array(Image.open(io.BytesIO(r.content)));expected=np.array(Image.open(io.BytesIO(temporal.png(np.full((256,256),value),job['lo'],job['hi'],temporal.COLORS.get(job['mode'],temporal.COLORS['mean'])))))[0,0]
                assert np.any(np.all(arr==expected,axis=2)),(job['mode'],expected,np.unique(arr.reshape(-1,4),axis=0)[:10])
                return r.content
            mean,body=post('mean');cached=check_tile(mean,63);assert mean['count']==3 and mean['calendar_days']==7
            delta,_=post('change',lo=-100,hi=100);assert delta['dates']==[d0,d2];check_tile(delta,40)
            std,_=post('std',hi=50);check_tile(std,np.std([43,63,83]))
            persist,_=post('persistence');check_tile(persist,100/3)
            for n in (7,14,30):
                roll,_=post(f'rolling{n}',start=d2);assert roll['calendar_days']==n and roll['dates']==[d0,d1,d2];check_tile(roll,63)
            r=client.post('/api/temporal/series',json=dict(start=d0,end=d2,mode='points',coordinates=[point],threshold=70));assert r.status_code==200,r.text
            rows=r.json()['rows'];assert [r['mean'] for r in rows]==[43,63,83] and [r['above_threshold_percent'] for r in rows]==[0,0,100]
            for mode,geometry in [('region',polygon),('line',[point,ll(502400,4401500)])]:
                r=client.post('/api/temporal/series',json=dict(start=d0,end=d2,mode=mode,coordinates=geometry,threshold=70));assert r.status_code==200,r.text;assert len(r.json()['rows'])==3
            assert client.post('/api/temporal/map',json={**body,'mode':'change','start':d1,'end':d1}).status_code==422
            assert client.post('/api/temporal/map',json={**body,'mode':'std','start':d2,'end':d2}).status_code==422
            assert client.get('/temporal.js').status_code==200
            cors=client.options('/api/temporal/map',headers={'Origin':'https://shaynegeo.github.io','Access-Control-Request-Method':'POST','Access-Control-Request-Headers':'content-type'});assert cors.status_code==200
            # Verify cache reads without recomputing the raster arrays.
            original=temporal.aligned
            temporal.aligned=lambda *args:(_ for _ in ()).throw(AssertionError('Unexpected recomputation'))
            assert client.get(f"/api/temporal/tiles/{mean['key']}/{z}/{x}/{y}.png").content==cached
            temporal.aligned=original
            # A changed source invalidates a previously registered map immediately.
            path=root/'Firecon_Westwide_20261029.tif';path.touch()
            assert client.get(f"/api/temporal/tiles/{mean['key']}/{z}/{x}/{y}.png").status_code in (404,409)
        print('PASS: temporal formulas, NoData/coverage, actual rendered tiles, all seven map modes, rolling calendar windows, all three time-series geometries, invalid requests, revision invalidation, persistent tile reuse, static frontend, CORS.')
if __name__=='__main__':main()
