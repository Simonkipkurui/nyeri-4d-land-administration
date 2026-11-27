// Source-sheet reference points, not a reverse geocoder, parcel corners, or a legal boundary lookup.
const valid = (p) => Array.isArray(p) && p.length===2 && p.every(Number.isFinite) && Math.abs(p[0])<=180 && Math.abs(p[1])<=90;
export function rankedCentres(roots,study,point,limit=3){
 if(!Array.isArray(roots)||!study||!valid(point))return [];
 const d=Math.PI/180,items=[];
 const visit=n=>{if(n.study!==study)return;if(n.kind==='source_unit'&&valid(n.centroid_wgs84)){
 const [lon,lat]=n.centroid_wgs84, a=Math.sin((lat-point[1])*d/2)**2+Math.cos(point[1]*d)*Math.cos(lat*d)*Math.sin((lon-point[0])*d/2)**2;
 items.push({unit:n,km:2*6371.0088*Math.asin(Math.sqrt(Math.min(1,Math.max(0,a))))});}else for(const c of n.children||[])visit(c);};
 for(const r of roots)visit(r);return items.sort((a,b)=>a.km-b.km||String(a.unit.id).localeCompare(String(b.unit.id))).slice(0,limit);
}
export function mountNearby(root,{nodes,study,mapCentre,fit,current}){
 const elem=(tag,text)=>{const x=document.createElement(tag);if(text!==undefined)x.textContent=text;return x;};
 const box=elem('details'),title=elem('summary','Find sheets near a point');box.append(title);const help=elem('p','Search the selected map case by distance to each source unit’s recorded centre. This does not identify a parcel or prove the point lies inside a sheet. Coordinates stay in this view.');box.append(help);
 const form=elem('form');form.className='nearbyForm';const input=(label,min,max)=>{const lab=elem('label',label),n=elem('input');n.type='number';n.step='any';n.min=String(min);n.max=String(max);n.required=true;lab.append(n);form.append(lab);return n;};
 const lat=input('Latitude (−90 to 90)',-90,90),lon=input('Longitude (−180 to 180)',-180,180);const go=elem('button','Find nearest sheets');go.type='submit';const centre=elem('button','Use map centre');centre.type='button';form.append(go,centre);box.append(form);const list=elem('div');list.className='nearbyList';const status=elem('p');status.setAttribute('role','status');box.append(status,list);root.replaceChildren(box);
 const fresh=()=>box.isConnected&&current();const show=()=>{if(!fresh())return;list.replaceChildren();if(!form.reportValidity())return;const point=[lon.valueAsNumber,lat.valueAsNumber],rows=rankedCentres(nodes,study,point);status.textContent=rows.length?`Nearest ${rows.length} source-sheet centres in ${study}; approximate spherical distances.`:'No documented sheet centres for this case.';
 for(const {unit,km} of rows){const b=elem('button',`${unit.name} — ${km<1?Math.round(km*1000)+' m':km.toFixed(2)+' km'}`);b.type='button';b.onclick=()=>{if(fresh())fit(unit);};list.append(b);}};
 form.onsubmit=e=>{e.preventDefault();show();};centre.onclick=()=>{if(!fresh())return;const p=mapCentre();if(!valid(p)){status.textContent='Map centre unavailable.';return;}lon.value=p[0].toFixed(6);lat.value=p[1].toFixed(6);show();};
}
