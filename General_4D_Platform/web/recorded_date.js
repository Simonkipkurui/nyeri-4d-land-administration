// A UTC cut-off limits recorded evidence, never legal rights or historic geometry.
export function onRecordBy(history, uid, day){
 if(!/^\d{4}-\d\d-\d\d$/.test(day))return null;
 const start=Date.parse(day+'T00:00:00Z');if(!Number.isFinite(start)||new Date(start).toISOString().slice(0,10)!==day)return null;
 const result={onRecord:[],later:0,undated:0};if(!Array.isArray(history))return null;
 for(const event of history){if(event.uid!==uid||event.not_legal_event!==true)continue;const raw=event.recorded_at;
 if(typeof raw!=='string'||!/^\d{4}-\d\d-\d\d(?:T\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d))?$/.test(raw)){result.undated++;continue;}const time=Date.parse(raw),calendar=Date.parse(raw.slice(0,10)+'T00:00:00Z');if(!Number.isFinite(time)||!Number.isFinite(calendar)||new Date(calendar).toISOString().slice(0,10)!==raw.slice(0,10)){result.undated++;continue;}
 if(time<start+86400000)result.onRecord.push({time,description:String(event.description||event.event_type||'Source event')});else result.later++;}
 result.onRecord.sort((a,b)=>a.time-b.time);return result;
}
export function mountRecordedDate(root,data){
 const e=(tag,label)=>{const n=document.createElement(tag);if(label!==undefined)n.textContent=label;return n;};const box=e('details');box.className='asOfRecord';box.append(e('summary','What had been recorded by a date?'),e('p','Checks processing entries for this representation through the end of the selected UTC day. It does not reconstruct ownership or a boundary on that day.'));
 const form=e('form'),label=e('label','Recorded by (UTC)'),field=e('input');field.type='date';field.required=true;field.value=new Date().toISOString().slice(0,10);label.append(field);const submit=e('button','Check recorded entries');submit.type='submit';form.append(label,submit);const status=e('p');status.setAttribute('role','status');const list=e('div');box.append(form,status,list);root.append(box);
 form.onsubmit=event=>{event.preventDefault();if(!box.isConnected)return;const r=onRecordBy(data.history,data.feature.properties.uid,field.value);list.replaceChildren();if(!r){status.textContent='Date or source history unavailable.';return;}status.textContent=`${r.onRecord.length} recorded by ${field.value} UTC; ${r.later} later; ${r.undated} without a usable timestamp. Legal status on that date: not determined by these entries.`;for(const row of r.onRecord)list.append(e('p',new Date(row.time).toISOString().slice(0,10)+' — '+row.description));};
}
