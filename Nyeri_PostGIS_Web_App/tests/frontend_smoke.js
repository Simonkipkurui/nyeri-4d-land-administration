#!/usr/bin/env node
'use strict';
/* ISOLATED FRONTEND SMOKE HARNESS. No live server, browser, network or runtime DB.
 * Uses the actual packaged GeoJSON/manifest as read-only fixtures. Authentication,
 * review responses and failure cases are deliberately mocked in memory. It checks
 * script execution and DOM intent, not browser layout, pixel output or security
 * enforcement by the real backend. Run: node tests/frontend_smoke.js [app-root]
 * Optional app-root allows the same tests to inspect a different prepared case.
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(process.argv[2] || path.join(__dirname, '..'));
const html = fs.readFileSync(path.join(root, 'web', 'index.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const read = name => JSON.parse(fs.readFileSync(path.join(root, 'data', name), 'utf8'));
const manifest = read('manifest.json');
const parcels = read('parcels.geojson');
const observations = read('observations.geojson');
const gazetteer = read('gazetteer.json');
const lineage = read('lineage.json');
const methodology = read('methodology.json');
const optional = (name, fallback) => fs.existsSync(path.join(root, 'data', name)) ? read(name) : fallback;
const eoStatus = optional('eo/status.json', {state:'not_run',summary:'EO files absent in this test snapshot.',epochs:[],warnings:[],files:[],metrics:{},retrieved_at:null});
const eo = {status:eoStatus,layers:optional('eo/layers.json',{layers:[],notes:[]}),metrics:eoStatus.metrics,parcel_signals:optional('eo/parcel_signals.json',{by_uid:{},notes:[]})};
const first = parcels.features[0];
let assertions = 0;
function check(condition, message) { assert.ok(condition, message); assertions++; }

// Intentionally minimal fake DOM. Any unexpected DOM API fails loudly.
const nodesById = new Map();
class Element {
 constructor(tag, text='') { this.tagName=tag.toUpperCase();this.children=[];this.parentNode=null;this.attributes={};this.dataset={};this.style={};this._text=text;this._value='';this.className='';this.checked=false;this.disabled=false;this.hidden=false;this.handlers={};this.open=false;this.width=820;this.height=560; }
 set id(v){this._id=v;nodesById.set(v,this);} get id(){return this._id;}
 set textContent(v){this.children=[];this._text=String(v);} get textContent(){return this._text+this.children.map(c=>c.textContent).join('');}
 set value(v){this._value=String(v);} get value(){return this._value || (this.tagName==='SELECT'?this.options.find(o=>!o.disabled)?.value || '':'');}
 get childNodes(){return this.children;}
 get options(){return this.children.filter(n=>n.tagName==='OPTION');}
 get elements(){const out=[];const walk=n=>{for(const c of n.children){if(['INPUT','TEXTAREA','BUTTON','SELECT'].includes(c.tagName))out.push(c);walk(c);}};walk(this);return out;}
 get classList(){return {add:name=>{this.className+=' '+name;},remove:name=>{this.className=this.className.split(' ').filter(v=>v!==name).join(' ');},toggle:(name,on)=>{this.className=this.className.split(' ').filter(v=>v!==name).join(' ')+(on?' '+name:'');}};}
 append(...children){for(let c of children){if(typeof c==='string')c=new Element('#text',c);this.children.push(c);c.parentNode=this;}}
 replaceChildren(...children){this.children=[];this._text='';this.append(...children);}
 setAttribute(k,v){this.attributes[k]=String(v);if(k==='id')this.id=v;if(k==='class')this.className=v;if(k==='value')this.value=v;}
 getAttribute(k){return this.attributes[k];}
 addEventListener(type,callback){(this.handlers[type] ||= []).push(callback);}
 async emit(type,event={}){await Promise.all((this.handlers[type]||[]).map(fn=>fn({preventDefault(){},target:this,...event})));}
 focus(){document.activeElement=this;}
 showModal(){this.open=true;}
 close(){this.open=false;void this.emit('close');}
 getBoundingClientRect(){return {width:820,height:560,left:0,top:0};}
 setPointerCapture(){}
 getContext(){return context;}
}
const paintCalls = new Map();
const context = new Proxy({}, {get:(obj,key)=>key in obj?obj[key]:(...args)=>paintCalls.set(key,(paintCalls.get(key)||0)+1),set:(obj,key,value)=>(obj[key]=value,true)});
const document = {body:new Element('body'),createElement:tag=>new Element(tag),createTextNode:text=>new Element('#text',text),getElementById:id=>nodesById.get(id),querySelectorAll:selector=>{
 if(selector==='[data-workspace]')return [...nodesById.values()].filter(n=>n.dataset.workspace);
 throw new Error('Unsupported fake DOM selector: '+selector);
}};
// Parse only static tags; generated DOM uses the methods above. No HTML evaluation.
const bodyMarkup = html.slice(html.indexOf('<body>')+6, html.indexOf('<script>'));
const stack=[document.body];
for(const token of bodyMarkup.match(/<[^>]+>|[^<]+/g)||[]){
 if(token.startsWith('<!--'))continue;
 if(token.startsWith('</')){const tag=token.slice(2).match(/^\w[\w-]*/)?.[0]?.toUpperCase();for(let i=stack.length-1;i>0;i--)if(stack[i].tagName===tag){stack.length=i;break;}continue;}
 if(!token.startsWith('<')){stack.at(-1).append(document.createTextNode(token));continue;}
 const tag=token.match(/^<([\w-]+)/)?.[1];if(!tag)continue;const el=new Element(tag);
 const attrs=token.slice(tag.length+1,-1);for(const a of attrs.matchAll(/([\w-]+)(?:="([^"]*)")?/g)){const [full,k,v]=a;el.setAttribute(k,v??'');if(k.startsWith('data-'))el.dataset[k.slice(5)]=v;if(k==='checked')el.checked=true;if(k==='hidden')el.hidden=true;if(k==='disabled')el.disabled=true;}
 stack.at(-1).append(el);if(!['input','br','hr','meta','link','img','path','rect','circle'].includes(tag)&&!token.endsWith('/>'))stack.push(el);
}
const $=id=>{const n=document.getElementById(id);if(!n)throw new Error('Missing element '+id);return n;};
const requests=[];let session=null;let requestRecords=[];let ledger=[];let failurePath=null;
const csrf='isolated-harness-csrf-not-a-real-token';
function response(payload,status=200){return {ok:status<400,status,statusText:status<400?'OK':'Mock failure',json:async()=>payload};}
async function fetchMock(url,options={}){
 check(String(url).startsWith('/api/'), 'Every fetch stays on a contracted local API path');
 const method=options.method||'GET';const body=options.body?JSON.parse(options.body):null;
 requests.push({url,method,headers:options.headers,credentials:options.credentials,body:url==='/api/login'?null:body});
 if(url===failurePath)return response({detail:'Isolated failure test'},503);
 if(url==='/api/health')return response({status:'ok',mode:'local',case_study:manifest.case_study});
 if(url==='/api/manifest')return response(manifest);
 if(url==='/api/map')return response({parcels,observations});
 if(url==='/api/me')return response({user:session,csrf_token:session?csrf:null});
 if(url==='/api/login'){
  check($('loginPassword').value==='', 'Password input is cleared before fetch');
  session={username:body.username,role:'reviewer'};return response({user:session,csrf_token:csrf});
 }
 if(url==='/api/logout'){check(options.headers['X-CSRF-Token']===csrf,'Logout carries CSRF');session=null;return response({ok:true});}
 if(url==='/api/eo')return response(eo);
 if(url==='/api/methodology')return response(methodology);
 if(url==='/api/integrations')return response({items:[]});
 if(url.startsWith('/api/gazetteer')){const q=new URL('http://local'+url).searchParams.get('q')||'';return response({...gazetteer,entities:gazetteer.entities.filter(e=>JSON.stringify(e).toLowerCase().includes(q.toLowerCase()))});}
 if(url.startsWith('/api/parcels/')){const uid=decodeURIComponent(url.slice('/api/parcels/'.length)),feature=parcels.features.find(f=>f.properties.uid===uid);return feature?response({feature,observations:observations.features.filter(o=>o.properties.nearest_parcel_uid===uid).map(o=>o.properties),eo_signal:eo.parcel_signals.by_uid[uid]||null,history:lineage.events.filter(e=>e.uid===uid)}):response({detail:'Unknown UID'},404);}
 if(url==='/api/requests'&&method==='GET')return response({items:requestRecords});
 if(url==='/api/requests'&&method==='POST'){check(options.headers['X-CSRF-Token']===csrf,'Create request carries CSRF');const r={...body,id:'isolated-review',status:'submitted',created_by:session.username,created_at:manifest.generated_at};requestRecords=[r];ledger=[];return response(r,201);}
 if(url==='/api/requests/isolated-review')return response({request:requestRecords[0],events:ledger});
 if(url==='/api/requests/isolated-review/events'){check(options.headers['X-CSRF-Token']===csrf,'Append event carries CSRF');ledger.push({...body,created_at:manifest.generated_at,actor:session.username});requestRecords[0].status=body.action==='close_review'?'closed':'in_review';return response({request:requestRecords[0],event:ledger.at(-1)});}
 throw new Error('Unexpected mock endpoint '+method+' '+url);
}
const frameQueue=[];
const sandbox={console,document,fetch:fetchMock,AbortController,setTimeout,clearTimeout,URL,Image:class{set src(value){this.requestedSource=value;}},ResizeObserver:class{observe(){}},requestAnimationFrame:fn=>frameQueue.push(fn),window:{devicePixelRatio:1,addEventListener(){}}};
sandbox.window.document=document;
const exposed=['state','camera','boot','api','geometryBounds','validBounds','pointInGeometry','project','unproject','screen','geographic','fitBounds','drawMap','zoom','applyFilters','setMode','resetFilters','selectParcel','selectObservation','clearSelection','renderResults','renderManifest','renderParcel','renderSignal','renderEO','loadEO','safeAssetName','loadOverlay','getLayers','loadGazetteer','locateGazetteer','structured','updateAuth','login','logout','loadRequests','createRequest','selectRequest','renderRequestDetail','loadMethodology','switchWorkspace'];
const instrumented=script.replace('renderPlaceholder();updateAuth();boot();',`globalThis.__test={${exposed.join(',')}};`);
check(instrumented!==script,'Test hook replacement is exact; production file has no test hook');
new vm.Script(script,{filename:'index.inline.js'});
vm.runInNewContext(instrumented,sandbox,{filename:'frontend_smoke.inline.js'});
const ui=sandbox.__test;
function countNodes(root){return 1+root.children.reduce((n,c)=>n+countNodes(c),0);}
async function main(){
 check(!/\b(innerHTML|outerHTML|insertAdjacentHTML|eval)\b/.test(script),'No unsafe HTML insertion or eval');
 check(!/localStorage|sessionStorage|indexedDB/.test(script),'No browser-persistent application storage');
 check(!/<script[^>]+src=|<link[^>]+https?:/i.test(html),'No external script/font/CDN dependency');
 check(!/Nyeri|Kisii/.test(html),'No hard-coded case names in frontend');
 await ui.boot();
 check(ui.state.parcels.length===manifest.counts.active_parcels,'Boot loads actual active parcel count');
 check(ui.state.observations.length===manifest.counts.observations,'Boot loads actual RTK count');
 check($('caseTitle').textContent.includes(manifest.case_study),'Case title derives from manifest');
 check(!$('mapEmpty').hidden===false,'Loaded map removes empty-state cover');
 check($('featureResults').children.length<=35,'Feature list DOM is bounded to 35 results');
 check(countNodes(document.body)<5000,'Initial DOM stays below 5,000 nodes');
 ui.drawMap();check(paintCalls.get('fill')>0&&paintCalls.get('arc')>0,'Canvas receives real geometry/point draw commands');
 const p=parcels.features[0].geometry.type==='Polygon'?parcels.features[0].geometry.coordinates[0][0]:parcels.features[0].geometry.coordinates[0][0][0];
 const projected=ui.project(p),roundTrip=ui.unproject(projected);check(Math.abs(roundTrip[0]-p[0])<1e-10&&Math.abs(roundTrip[1]-p[1])<1e-10,'Geographic projection round trip');
 const pixel=ui.screen(p),geo=ui.geographic(...pixel);check(Math.abs(geo[0]-p[0])<1e-10&&Math.abs(geo[1]-p[1])<1e-10,'Screen conversion round trip');
 const before=ui.geographic(130,160);ui.zoom(2,130,160);const after=ui.geographic(130,160);check(Math.abs(before[0]-after[0])<1e-10&&Math.abs(before[1]-after[1])<1e-10,'Zoom is anchored at pointer');
 // Synthetic geometry here is a unit test fixture only, never displayed in production.
 const hole={type:'Polygon',coordinates:[[[0,0],[4,0],[4,4],[0,4],[0,0]],[[1,1],[3,1],[3,3],[1,3],[1,1]]]};
 check(ui.pointInGeometry([.5,.5],hole)&&!ui.pointInGeometry([2,2],hole),'Hit testing excludes polygon holes');
 check(ui.pointInGeometry([.5,.5],{type:'MultiPolygon',coordinates:[hole.coordinates]}),'MultiPolygon hit testing');
 const sheet=first.properties.map_sheet;$('sheetFilter').value=sheet;ui.applyFilters();check(ui.state.filtered.every(i=>parcels.features[i].properties.map_sheet===sheet),'Source-sheet filter preserves context');
 ui.resetFilters();$('unresolvedFilter').checked=true;ui.applyFilters();check(ui.state.filtered.length===parcels.features.filter(f=>f.properties.id_status==='UNRESOLVED'||f.properties.parcel_id==null||f.properties.parcel_id==='').length,'Unresolved filter uses actual source status');
 check($('featureResults').textContent.includes('Unresolved parcel ID'),'Blank IDs have explicit unresolved labeling');
 ui.resetFilters();$('featureSearch').value=first.properties.uid;ui.applyFilters();check(ui.state.filtered.length===1,'UID search selects a unique representation');
 $('featureSearch').value=first.properties.source;ui.applyFilters();check(ui.state.filtered.length>0,'Source path search');
 ui.resetFilters();await ui.selectParcel(first.properties.uid,true);check($('inspector').textContent.includes(first.properties.source),'Source provenance visible in selected parcel');
 check($('inspector').textContent.includes('Processing lineage'),'Processing lineage rendered from detail API');
 ui.selectObservation(observations.features[0].properties.uid,true);check($('inspector').textContent.includes('unconfirmed hypotheses'),'RTK interpretation caution displayed');
 check($('inspector').textContent.includes('not positional error'),'RTK distance not mislabeled as accuracy');
 await ui.loadGazetteer();check($('gazResults').children.length===gazetteer.entities.length,'Gazetteer uses real source entities');
 ui.locateGazetteer(gazetteer.entities[0]);check(ui.state.filtered.length===gazetteer.entities[0].parcel_uids.length,'Gazetteer zoom filters related source geometry');
 ui.resetFilters();
 await ui.loadEO();check($('eoStatus').textContent.includes(eoStatus.summary),'Actual EO status rendered');
 if(!eo.layers.layers.length)check($('eoLayers').textContent.includes('No geographic PNG overlays'),'EO absence is explicit');
 for(const value of ['../x.png','x/../y.png','https://remote/x.png','a%2fb.png','x\\a.png','x..png'])check(ui.safeAssetName(value)===null,'Reject unsafe asset '+value);
 check(ui.safeAssetName('local-layer.png')==='local-layer.png','Accept safe local EO asset name');
 const imageCount=ui.state.eoSequence;ui.loadOverlay({image:'../escape.png',bounds_wgs84:manifest.bbox_wgs84,id:'malicious'});check(ui.state.eoSequence===imageCount,'Unsafe overlay is never fetched');
 const malicious='<img src=x onerror=alert(1)>';const box=document.createElement('div');ui.structured(box,{source:malicious});check(box.textContent.includes(malicious)&&!box.children.some(n=>n.tagName==='IMG'),'Untrusted metadata stays literal text');
 const oversized=document.createElement('div');ui.structured(oversized,Object.fromEntries(Array.from({length:1000},(_,i)=>['k'+i,{a:i,b:i,c:i}])));check(countNodes(oversized)<1500,'Nested metadata has a shared display budget');
 const previousCase=ui.state.manifest;ui.state.manifest={...previousCase,case_study:malicious};ui.clearSelection();ui.renderManifest();check($('caseTitle').textContent.includes(malicious),'Case names inserted as text');ui.state.manifest=previousCase;ui.renderManifest();
 await ui.loadMethodology();check($('methodStages').textContent.includes(methodology.stages[0].title),'Methodology stages use source baseline');
 ui.state.user={username:'isolated-viewer',role:'viewer'};ui.updateAuth();check($('createRequestButton').disabled,'Viewer create controls disabled');ui.state.user=null;ui.updateAuth();
 $('loginUsername').value='isolated-reviewer';$('loginPassword').value='ephemeral-harness-only';await ui.login({preventDefault(){}});check(ui.state.csrf===csrf&&ui.state.user.role==='reviewer','Login captures user and CSRF only in memory');
 check($('loginPassword').value===''&&$('loginUsername').value==='','Credential fields cleared');
 $('requestUid').value=first.properties.uid;$('requestSummary').value='Isolated smoke test, not a real research request.';$('requestEvidence').value=first.properties.source;await ui.createRequest({preventDefault(){}});check(requestRecords.length===1,'Mock request creation completed');
 check($('eventAction').value==='start_review','Submitted request defaults to valid start-review action');
 $('eventNotes').value='Isolated test review started.';await $('eventAction').parentNode.parentNode.emit('submit');check(requestRecords[0].status==='in_review','Mock event append completed');
 check($('eventAction').options.find(o=>o.value==='start_review').disabled,'In-review request disables redundant start action');
 $('eventAction').value='close_review';await $('eventAction').emit('change');check($('eventEvidence').required,'Closure evidence field is required');
 $('eventNotes').value='';$('eventEvidence').value='';const eventCount=ledger.length;await $('eventAction').parentNode.parentNode.emit('submit');check(ledger.length===eventCount,'Close review with missing evidence is not submitted');
 $('eventNotes').value='Isolated closure reason.';$('eventEvidence').value=first.properties.source;await $('eventAction').parentNode.parentNode.emit('submit');check($('requestDetail').textContent.includes('not legal approval'),'Closed review remains explicitly non-legal');
 check(requests.filter(r=>r.method==='POST').every(r=>r.credentials==='same-origin'),'Mutation requests use same-origin cookie credentials');
 await ui.logout();check(ui.state.csrf===null&&ui.state.user===null,'Logout clears in-memory auth');
 failurePath='/api/map';await ui.boot();check($('mapEmptyMessage').textContent.includes('does not substitute mock geometry'),'Map failure is explicit, not replaced with dummy map');check(!$('retryData').hidden,'Map API failure offers retry');failurePath=null;
 console.log(`PASS: ${assertions} frontend assertions. Actual fixture case: ${manifest.case_study}; ${parcels.features.length} parcels; ${observations.features.length} observations.`);
 console.log('ISOLATED ONLY: fake DOM/canvas and mocked endpoints. No live API, browser pixels, HTTP cookie policy, or backend authorization assertions.');
}
main().catch(err=>{console.error(err.stack);process.exitCode=1;});
