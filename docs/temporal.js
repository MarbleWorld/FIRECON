'use strict';
// Shared app.js state is used intentionally. Daily tools remain tied to the selected day.
(()=>{
let activeMap=null,mapSeq=0,seriesSeq=0,series=null,lastCatalog=null,loadingSeries=false;
const labels={change:'Daily change',mean:'Period mean',std:'Temporal variability (SD)',persistence:'Threshold persistence',rolling7:'7-day rolling mean',rolling14:'14-day rolling mean',rolling30:'30-day rolling mean'};
const post=(path,data)=>request(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
function sync(c){
 const previous=lastCatalog;lastCatalog=c;const dates=c.dates;
 for(const id of ['periodStart','periodEnd']){
  const el=$(id),old=el.value;
  if(JSON.stringify(previous?.dates)!==JSON.stringify(dates)||!el.options.length){el.replaceChildren(...dates.map(d=>new Option(d,d)));el.disabled=!dates.length;el.value=dates.includes(old)?old:(id==='periodStart'?dates[Math.max(0,dates.length-30)]:dates.at(-1))||'';}
 }
 $('applyTemporal').disabled=!dates.length;updateSeriesButton();
 if(previous&&series&&(!$('periodStart').value||!$('periodEnd').value||series.start!==$('periodStart').value||series.end!==$('periodEnd').value))resetSeries('Period changed. Run time series.');
 if(activeMap&&Object.entries(activeMap.revisions).some(([d,r])=>c.revisions[d]!==r)){returnDaily();note('temporalStatus','A source changed. Reapply the temporal product.',true)}
 if(series&&series.rows.some(r=>c.revisions[r.date]!==r.revision)){resetSeries('A source changed. Rerun time series.')}
}
function updateSeriesButton(){$('runSeries').disabled=loadingSeries||!meta||!coords.length||!lastCatalog?.dates.length}
function resetSeries(msg='Selection or period changed. Run time series.'){++seriesSeq;loadingSeries=false;series=null;$('seriesPanel').classList.add('hidden');note('seriesStatus',coords.length?msg:'Select geometry to begin.');updateSeriesButton()}
function returnDaily(){++mapSeq;activeMap=null;$('temporalMode').value='daily';note('temporalStatus','Daily map. Select a temporal product to compare dates.');if(meta){note('mapDate','Firecon · '+date);note('mapSubtitle',`${meta.width.toLocaleString()} × ${meta.height.toLocaleString()} native cells`);note('unit',meta.unit?'('+meta.unit+')':'');render()}}
function dailyChanged(){++mapSeq;if(activeMap){activeMap=null;$('temporalMode').value='daily';note('temporalStatus','Selected daily date changed. Apply a temporal product again if needed.')}updateSeriesButton();queueMicrotask(updateSeriesButton)}
function disconnect(){activeMap=null;++mapSeq;lastCatalog=null;resetSeries();$('periodStart').replaceChildren();$('periodEnd').replaceChildren();$('temporalMode').value='daily'}
window.temporalUI={sync,dailyChanged,disconnect,geometryChanged:()=>resetSeries(),active:()=>!!activeMap};
function modeChanged(){const mode=$('temporalMode').value;if(mode==='daily'){returnDaily();return}++mapSeq;const baseSpan=Math.max(1,Math.abs(Number($('hi').value)-Number($('lo').value))||100);$('tlo').value=mode==='change'?-baseSpan:mode==='mean'||mode.startsWith('rolling')?$('lo').value:0;$('thi').value=mode==='std'?baseSpan/2:mode==='persistence'?100:mode==='change'?baseSpan:$('hi').value;$('periodStart').disabled=!lastCatalog?.dates.length;note('temporalStatus',mode.startsWith('rolling')?'Rolling calendar window ends on the chosen end date (start is ignored for this map). Click Apply.':'Set the period and click Apply.');}
$('temporalMode').onchange=modeChanged;
function periodChanged(){++mapSeq;resetSeries('Period changed. Run time series.');note('temporalStatus','Period changed. Apply map product to update the layer.')}
$('periodStart').onchange=periodChanged;$('periodEnd').onchange=periodChanged;
$('useSelected').onclick=()=>{if(date){$('periodEnd').value=date;periodChanged()}};
$('allPeriod').onclick=()=>{if(lastCatalog?.dates.length){$('periodStart').value=lastCatalog.dates[0];$('periodEnd').value=lastCatalog.latest;periodChanged()}};
for(const id of ['mapThreshold','coverage','tlo','thi'])$(id).oninput=()=>{++mapSeq;note('temporalStatus','Settings changed. Apply map product to update the layer.')};
function period(){const start=$('periodStart').value,end=$('periodEnd').value;if(!start||!end)throw Error('Choose a published date range.');return {start,end}}
$('applyTemporal').onclick=async()=>{
 const mode=$('temporalMode').value;if(mode==='daily'){returnDaily();return}const seq=++mapSeq;try{
 const p=period();if(mode.startsWith('rolling'))p.start=p.end;
 const input={...p,mode,threshold:Number($('mapThreshold').value),min_coverage:Number($('coverage').value),lo:Number($('tlo').value),hi:Number($('thi').value)};
 if(['mapThreshold','coverage','tlo','thi'].some(id=>!$(id).value))throw Error('Fill all temporal map settings.');
 note('temporalStatus','Preparing temporal layer…');const d=await post('/api/temporal/map',input);if(seq!==mapSeq)return;
 activeMap=d;const b=d.bounds;if(layer)map.removeLayer(layer);layer=L.tileLayer(base+`/api/temporal/tiles/${d.key}/{z}/{x}/{y}.png`,{opacity:Number($('opacity').value)/100,maxZoom:19,noWrap:true,bounds:[[b[1],b[0]],[b[3],b[2]]],keepBuffer:2,updateWhenIdle:true}).addTo(map);
 let failures=0;layer.on('tileerror',()=>{if(++failures===2&&activeMap?.key===d.key)note('temporalStatus','Some temporal tiles failed. Reapply the layer or select a shorter period.',true)});
 note('mapDate',labels[d.mode]);note('mapSubtitle',`${d.start} to ${d.end} · ${d.count} observations`);note('legendTitle',labels[d.mode].toUpperCase());note('unit',d.unit?'('+d.unit+')':'');$('gradient').style.background='linear-gradient(to right,'+d.colors.join(',')+')';note('legLo',fmt(d.lo));note('legMid',fmt((d.lo+d.hi)/2));note('legHi',fmt(d.hi));
 note('temporalStatus',`${d.count} published observations${d.mode==='change'?' · both endpoints required':` across ${d.calendar_days} calendar days · min ${d.min_coverage}% valid observations`}. ${d.mode==='persistence'?`Threshold ≥ ${d.threshold}; denominator is valid observations. `:''}Display-grid estimates; first tile computation may take time. Daily analysis and TIFF export use ${date}.`);
 }catch(e){if(seq===mapSeq)note('temporalStatus',e.message,true)}
};
const oldFit=$('fit').onclick;$('fit').onclick=()=>{if(activeMap){const b=activeMap.bounds;map.fitBounds([[b[1],b[0]],[b[3],b[2]]],{padding:[15,15]})}else oldFit()};
function drawSeries(){if(!series)return;const rows=series.rows,k=$('seriesMetric').value,svg=$('seriesChart');svg.replaceChildren();const ns='http://www.w3.org/2000/svg';const el=(tag,attrs,txt)=>{const n=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([a,v])=>n.setAttribute(a,v));if(txt!==undefined)n.textContent=txt;svg.append(n);return n};
 const vals=rows.flatMap(r=>k==='mean'?[r.mean,r.p10,r.p90]:[r[k]]).filter(Number.isFinite);if(!vals.length){note('seriesAxis','No valid observations for this metric.');return}let lo=Math.min(...vals),hi=Math.max(...vals);if(k.endsWith('percent')){lo=0;hi=100}if(lo===hi){lo-=.5;hi+=.5}const time=d=>Date.parse(d+'T00:00:00Z'),first=time(rows[0].date),last=time(rows.at(-1).date),day=86400000,x=r=>first===last?168:43+(time(r.date)-first)/(last-first)*254,y=v=>140-(v-lo)/(hi-lo)*123;
 for(const v of [lo,(lo+hi)/2,hi]){el('line',{x1:43,x2:297,y1:y(v),y2:y(v),stroke:'#344354'});el('text',{x:39,y:y(v)+3,fill:'#9caec1','font-size':9,'text-anchor':'end'},fmt(v))}
 // Draw disjoint line segments; unavailable dates remain gaps (never interpolate).
 let prev=null;for(const r of rows){const v=r[k];if(Number.isFinite(v)){if(prev&&time(r.date)-time(prev.date)===day)el('line',{x1:x(prev),y1:y(prev[k]),x2:x(r),y2:y(v),stroke:'#ffbb67','stroke-width':2});if(k==='mean'&&Number.isFinite(r.p10)&&Number.isFinite(r.p90))el('line',{x1:x(r),x2:x(r),y1:y(r.p10),y2:y(r.p90),stroke:'#8db4d4','stroke-opacity':.7,'stroke-width':2});const dot=el('circle',{cx:x(r),cy:y(v),r:rows.length>90?1.4:3,fill:'#ffbb67'});const title=document.createElementNS(ns,'title');title.textContent=`${r.date}: ${fmt(v)}`;dot.append(title);prev=r}else prev=null}
 el('text',{x:43,y:158,fill:'#9caec1','font-size':9},rows[0].date);el('text',{x:297,y:158,fill:'#9caec1','font-size':9,'text-anchor':'end'},rows.at(-1).date);note('seriesAxis',k==='mean'?'Orange: mean · blue: P10–P90 spatial range. Gaps indicate missing dates or values.':'Daily '+$('seriesMetric').selectedOptions[0].text+' · gaps are not interpolated.');
}
function showSeries(){const rows=series.rows,valid=rows.filter(r=>Number.isFinite(r.mean)),m=$('seriesMetrics');m.replaceChildren();const means=valid.map(r=>r.mean),avg=means.length?means.reduce((a,b)=>a+b,0)/means.length:null;[['Days analyzed',rows.length],['Days with values',valid.length],['Mean of daily means',fmt(avg)],['First to last Δ',valid.length>1?fmt(valid.at(-1).mean-valid[0].mean):'n/a']].forEach(([k,v])=>m.append(makeMetric(k,v)));$('seriesPanel').classList.remove('hidden');const t=$('seriesTable');t.replaceChildren();for(const r of rows.slice(-60).reverse())row(t,r.date,fmt(r.mean));if(rows.length>60)row(t,'Last 60 shown','CSV has all dates');drawSeries()}
$('seriesMetric').onchange=drawSeries;
$('runSeries').onclick=async()=>{
 if(!meta||!coords.length)return;const seq=++seriesSeq;loadingSeries=true;updateSeriesButton();series=null;$('seriesPanel').classList.add('hidden');try{const p=period(),threshold=Number($('threshold').value);if(!$('threshold').value||!Number.isFinite(threshold))throw Error('Enter a finite analysis threshold.');if(p.start>p.end)throw Error('Start date must not follow end date.');const chosen=lastCatalog.dates.filter(d=>p.start<=d&&d<=p.end);if(!chosen.length||chosen.length>366)throw Error('Select 1–366 published dates.');const revisions={...lastCatalog.revisions};const geometry=coords.map(p=>p.slice()),mode=shapeMode,rows=[];let unit=null;
 // One request per date keeps each computation bounded and permits progress updates.
 for(let i=0;i<chosen.length;i++){if(seq!==seriesSeq)return;const d=chosen[i];note('seriesStatus',`Analyzing original rasters · ${i+1}/${chosen.length} · ${d}`);const r=await post('/api/temporal/series',{start:d,end:d,mode,coordinates:geometry,threshold});if(seq!==seriesSeq)return;if(r.rows[0]?.revision!==revisions[d])throw Error('A raster changed during analysis. Run again.');if(unit!==null&&r.unit!==unit)throw Error('Source units differ across dates.');unit=r.unit;rows.push(...r.rows)}
 if(seq!==seriesSeq)return;if(rows.some(r=>lastCatalog.revisions[r.date]!==r.revision))throw Error('A source changed during analysis. Run again.');series={...p,mode,threshold,unit,rows};showSeries();note('seriesStatus',`${rows.length} published dates · original band 1 · ${rows.filter(r=>r.sampled).length} sampled dates. Daily coverage and grid/sample counts are in the CSV. No missing dates imputed.`);
 }catch(e){if(seq===seriesSeq)note('seriesStatus',e.message,true)}finally{if(seq===seriesSeq){loadingSeries=false;updateSeriesButton()}}
};
$('seriesCSV').onclick=()=>{if(!series)return;const fields=['date','revision','mean','median','min','max','std','p05','p10','p25','p75','p90','p95','above_threshold_percent','count','valid_percent','sampled'];save(csv([[...fields,'threshold','unit','geometry_mode'],...series.rows.map(r=>[...fields.map(k=>r[k]),series.threshold,series.unit,series.mode])]),`firecon_timeseries_${series.start}_${series.end}.csv`,'text/csv')};
if($('api').value)connect();
})();
