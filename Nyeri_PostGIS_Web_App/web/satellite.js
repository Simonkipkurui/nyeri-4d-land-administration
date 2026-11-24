'use strict';
window.NyeriSatellite={create(options){
 const {ctx,camera,screen,geographic,isAllowed,onChange}=options,$=id=>document.getElementById(id);
 const select=$('satelliteSource'),consent=$('satelliteConsent'),status=$('satelliteStatus'),credits=$('satelliteCredits');
 const cache=new Map();let generation=0,active=0,wanted=new Set(),enabled=false;
 const MAX_LAT=85.05112878,TILE=256,LIMIT=128,CONCURRENT=6;
 const latToTile=(lat,n)=>(1-Math.asinh(Math.tan(Math.max(-MAX_LAT,Math.min(MAX_LAT,lat))*Math.PI/180))/Math.PI)/2*n;
 const tileToLat=(y,n)=>Math.atan(Math.sinh(Math.PI*(1-2*y/n)))*180/Math.PI;
 function clear(){generation++;enabled=false;wanted.clear();for(const entry of cache.values()){clearTimeout(entry.timer);if(entry.image){entry.image.onload=entry.image.onerror=null;entry.image.src='data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=';}}cache.clear();active=0;credits.hidden=true;onChange();}
 function apply(){
  if(!isAllowed()||select.value!=='satellite'||!consent.checked){clear();status.textContent=select.value==='satellite'?'External imagery is off. Allow tile requests to use satellite context; earlier provider records cannot be erased.':'Parcel-only view. No external imagery requests are active.';return;}
  enabled=true;credits.hidden=false;status.textContent='Loading optional satellite/aerial context…';onChange();
 }
 function sync(){const ready=!!isAllowed();select.disabled=!ready;consent.disabled=!ready;$('satelliteRetry').disabled=!ready;if(!ready){select.value='none';consent.checked=false;clear();status.textContent='Satellite context is off until sign-in and study loading complete, and while dated EO is selected.';}}
 function pump(){
  if(!enabled||!isAllowed())return;
  for(const key of wanted){if(active>=CONCURRENT)break;const entry=cache.get(key);if(!entry||entry.state!=='queued')continue;
   const epoch=generation,image=new Image();entry.image=image;entry.state='loading';active++;
   image.crossOrigin='anonymous';image.referrerPolicy='no-referrer';
   const finish=ok=>{if(epoch!==generation||cache.get(key)!==entry||entry.state!=='loading')return;clearTimeout(entry.timer);entry.state=ok?'loaded':'error';active=Math.max(0,active-1);onChange();pump();};
   image.onload=()=>finish(image.naturalWidth>0);image.onerror=()=>finish(false);
   entry.timer=setTimeout(()=>{if(epoch!==generation||entry.state!=='loading')return;image.onload=image.onerror=null;image.src='data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=';finish(false);},25000);
   image.src=`https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/${entry.z}/${entry.y}/${entry.x}`;
  }
 }
 function prune(){for(const [key,entry]of cache){if(cache.size<=LIMIT)break;if(wanted.has(key))continue;clearTimeout(entry.timer);if(entry.state==='loading'){active=Math.max(0,active-1);entry.image.onload=entry.image.onerror=null;entry.image.src='data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=';}cache.delete(key);}}
 function draw(){
  if(!enabled||!isAllowed()||!camera.ready||!consent.checked)return false;
  const a=geographic(0,0),b=geographic(camera.width,camera.height),west=Math.max(-180,Math.min(a[0],b[0])),east=Math.min(180,Math.max(a[0],b[0])),south=Math.max(-MAX_LAT,Math.min(a[1],b[1])),north=Math.min(MAX_LAT,Math.max(a[1],b[1]));
  if(west>=east||south>=north){wanted.clear();status.textContent='This view is outside the satellite tile extent. Parcel geometry is unchanged.';return true;}
  let z=Math.max(0,Math.min(19,Math.floor(Math.log2(360*camera.scale*camera.cos/TILE)))),n,x0,x1,y0,y1;
  do{n=2**z;x0=Math.max(0,Math.floor((west+180)/360*n));x1=Math.min(n-1,Math.floor((east+180)/360*n));y0=Math.max(0,Math.floor(latToTile(north,n)));y1=Math.min(n-1,Math.floor(latToTile(south,n)));if((x1-x0+1)*(y1-y0+1)<=64||z===0)break;z--;}while(true);
  wanted=new Set();let loaded=0,errors=0,total=0;
  for(let y=y0;y<=y1;y++)for(let x=x0;x<=x1;x++){
   const key=`${z}/${y}/${x}`;wanted.add(key);total++;
   let entry=cache.get(key);if(!entry){entry={z,x,y,state:'queued',image:null};cache.set(key,entry);}
   if(entry.state==='error'){errors++;continue;}if(entry.state!=='loaded')continue;loaded++;
   const left=x/n*360-180,right=(x+1)/n*360-180,dx=screen([left,0])[0],dw=screen([right,0])[0]-dx;
   // Warp Web-Mercator tile rows to the retained geographic display, not source geometry.
   const image=entry.image,w=image.naturalWidth,h=image.naturalHeight;
   for(let row=0;row<h;row+=8){const height=Math.min(8,h-row),top=tileToLat(y+row/h,n),bottom=tileToLat(y+(row+height)/h,n),dy=screen([left,top])[1],dh=screen([left,bottom])[1]-dy;ctx.drawImage(image,0,row,w,height,dx,dy,dw,dh);}
  }
  prune();pump();status.textContent=errors?`Satellite coverage is incomplete (${errors} visible tiles unavailable). Use Retry or Parcel-only; source boundaries remain unchanged.`:`Satellite context: ${loaded}/${total} visible tiles loaded. Acquisition dates and local resolution are not verified.`;
  return true;
 }
 select.addEventListener('change',apply);consent.addEventListener('change',apply);
 $('satelliteRetry').addEventListener('click',()=>{if(!enabled)return;for(const[key,entry]of cache)if(entry.state==='error')cache.delete(key);onChange();});
 sync();return {draw,sync,reset(){select.value='none';consent.checked=false;clear();sync();},isEnabled(){return enabled&&isAllowed()&&consent.checked;}};
}};
