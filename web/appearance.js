// Appearance choices are held in memory until signed in, then stored server-side.
const themes=new Set(['system','light','dark','contrast']),palettes=new Set(['standard','colour_safe','monochrome']);
let prefs={theme:'system',map_palette:'standard'},dirty=false,api=null,isSignedIn=()=>false,redraw=()=>{},saving=0,saveQueue=Promise.resolve();
const media=window.matchMedia('(prefers-color-scheme: dark)');
export function resolvedTheme(){return prefs.theme==='system'?(media.matches?'dark':'light'):prefs.theme;}
export function mapColours(){
  const dark=resolvedTheme()==='dark';
  if(prefs.map_palette==='monochrome'){const c=dark?'#F2F6FA':'#172B35';return {prepared:c,review:c,unknown:c,observation:c,halo:dark?'#102129':'#FFFFFF',selection:dark?'#FFFFFF':'#000000'};}
  if(prefs.map_palette==='colour_safe')return dark?{prepared:'#79C7FF',review:'#EDC777',unknown:'#FDB7F3',observation:'#F2F6FA',halo:'#102129',selection:'#FFFFFF'}:{prepared:'#0066AD',review:'#8A5B00',unknown:'#A03A80',observation:'#303030',halo:'#FFFFFF',selection:'#000000'};
  return dark?{prepared:'#8BDAB9',review:'#F4CE7D',unknown:'#F9AAC8',observation:'#9AC7FF',halo:'#102129',selection:'#FFFFFF'}:{prepared:'#14634D',review:'#8A5B00',unknown:'#9A3854',observation:'#125BB0',halo:'#FFFFFF',selection:'#000000'};
}
export function fillColour(hex,alpha=.06){const h=hex.replace('#','');return `rgba(${parseInt(h.slice(0,2),16)},${parseInt(h.slice(2,4),16)},${parseInt(h.slice(4,6),16)},${alpha})`;}
function apply(){
  document.documentElement.dataset.theme=resolvedTheme();
  const c=mapColours();for(const key of ['prepared','review','unknown','observation'])document.documentElement.style.setProperty('--map-'+key,c[key]);
  document.getElementById('themeSelect').value=prefs.theme;document.getElementById('mapPaletteSelect').value=prefs.map_palette;redraw();
}
function status(text){document.getElementById('preferencesState').textContent=text;}
async function save(){
  if(!isSignedIn()){status('This choice applies to this visit. Sign in to save account preferences.');return;}
  const sequence=++saving,snapshot={...prefs},owner=isSignedIn();status('Saving your appearance choices…');
  saveQueue=saveQueue.catch(()=>{}).then(async()=>{
    if(sequence!==saving||isSignedIn()!==owner)return;
    try{await api('/api/preferences',{method:'PUT',body:snapshot});if(sequence===saving&&isSignedIn()===owner){dirty=false;status('Appearance choices saved to your account.');}}
    catch{if(sequence===saving)status('Choice applied for this visit. Account saving is unavailable; try again later.');}
  });
  await saveQueue;
}
export function setupAppearance(request,signedIn,onChange){
  api=request;isSignedIn=signedIn;redraw=onChange;
  document.getElementById('themeSelect').onchange=()=>{const v=document.getElementById('themeSelect').value;if(!themes.has(v))return;prefs.theme=v;dirty=true;apply();save();};
  document.getElementById('mapPaletteSelect').onchange=()=>{const v=document.getElementById('mapPaletteSelect').value;if(!palettes.has(v))return;prefs.map_palette=v;dirty=true;apply();save();};
  media.addEventListener('change',()=>{if(prefs.theme==='system')apply();});apply();
}
export function clearAccountAppearanceState(){dirty=false;saving++;status('This appearance applies to this visit. Sign in to load your account choices.');}
export async function syncAccountPreferences(){
  if(!isSignedIn())return;
  if(dirty){await save();return;}
  const generation=saving,owner=isSignedIn();
  try{const result=await api('/api/preferences');if(dirty||generation!==saving||isSignedIn()!==owner)return;if(!themes.has(result.theme)||!palettes.has(result.map_palette))throw new Error('Invalid preference shape');prefs={theme:result.theme,map_palette:result.map_palette};apply();status('Appearance choices saved to your account.');}
  catch{status('This choice applies for this visit. Account saving is not available yet.');}
}
