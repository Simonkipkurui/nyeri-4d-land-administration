'use strict';
// Offline Chromium contract test. No backend, server, sign-in, DB, service worker or tiles.
// node /absolute/path/to/workspace-browser.cjs [original-source-web-dir] [overlay-web-dir]
// UI_NODE_MODULES may point at the installed Playwright/Sparticuz node_modules directory.
const fs = require('node:fs'), path = require('node:path'), assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const mods = process.env.UI_NODE_MODULES || path.join(__dirname,'..','node_modules');
const {chromium: pw} = require(path.join(mods,'playwright-core'));
const chromium = require(path.join(mods,'@sparticuz/chromium/build/index.js')).default;
const original = path.resolve(process.argv[2] || path.join(__dirname,'..','web'));
const overlay = path.resolve(process.argv[3] || path.join(__dirname,'..','web'));
const origin = 'http://127.0.0.1:4173'; // Virtual origin: no process listens on this port for this test.
const imgPath = path.join(require('node:os').tmpdir(),'parcel-fixture-'+process.pid+'.png');
const mime = {'.html':'text/html','.js':'application/javascript','.css':'text/css','.svg':'image/svg+xml','.jpg':'image/jpeg','.woff2':'font/woff2'};
// Overlay takes precedence for every web file. Only ordinary flat static assets may be served.
const assets = new Map();
for (const root of [original,overlay]) for (const entry of fs.readdirSync(root,{withFileTypes:true})) {
  if (entry.isFile() && mime[path.extname(entry.name)]) assets.set(entry.name,{root,body:fs.readFileSync(path.join(root,entry.name))});
}
for (const n of ['index.html','portal.js','portal.css']) assert.equal(assets.get(n)?.root, overlay, 'Must use rebuilt '+n);
for (const n of ['signin.html','general.css','platform-mark.svg']) assert.ok(assets.has(n),'Missing static asset '+n);
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const pass = text => console.log('PASS '+text);
const deferred = () => {let resolve; const promise=new Promise(r=>resolve=r); return {promise,resolve};};
const bounded = (p,msg) => {let t; return Promise.race([p,new Promise((_,r)=>{t=setTimeout(()=>r(Error(msg)),6000);})]).finally(()=>clearTimeout(t));};
const suffix = s=>s+' m²';
const R = 6378137;
const ll = (x,y) => [x/R*180/Math.PI, Math.atan(Math.sinh(y/R))*180/Math.PI];
const extent = r=>[...ll(r[0],r[1]),...ll(r[2],r[3])];
const studyRecords = [
  {key:'demo-west',label:'West · invented study',bbox_wgs84:extent([-120,-120,230,240]),effective_role:'viewer'},
  {key:'demo-east',label:'East · invented study',bbox_wgs84:extent([700,700,1100,1100]),effective_role:'viewer'},
];
const [WEST,EAST]=studyRecords.map(s=>s.key);
const rectangle = (study,uid,parcel_id,map_sheet,rect,version='Working example')=>{
  const [x,y,X,Y]=rect,props={study,uid,parcel_id,map_sheet,registration_area:'Sample district',source:'Illustrative sketch',dataset_version:version,
    record_status:'PREPARED',id_status:'Synthetic ID',label:studyRecords.find(s=>s.key===study).label,area_m2:(X-x)*(Y-y)};
  return {rect,feature:{type:'Feature',id:uid,geometry:{type:'Polygon',coordinates:[[[x,y],[X,y],[X,Y],[x,Y],[x,y]].map(([a,b])=>ll(a,b))]},properties:props}};
};
const A=rectangle(WEST,'demo-w-amber','Amber 17','Sheet Kite',[0,0,90,90]);
const B=rectangle(WEST,'demo-w-blue','Blue 24','Sheet Sable',[42,66,112,106]);
const C=rectangle(EAST,'demo-e-coral','Coral 31','Sheet Finch',[800,800,860,860]);
const D=rectangle(EAST,'demo-e-lime','Lime 46','Sheet Finch',[830,830,900,880]);
const R1=rectangle(WEST,'demo-archive-one','Blue 24','Sheet Sable',[40,65,110,105],'Sketch one');
const R2=rectangle(WEST,'demo-archive-two','Blue 24','Sheet Sable',[45,70,116,111],'Sketch two');
const active=[A,B,C,D], archive=[R1,R2];
const id=r=>r.feature.id, props=r=>r.feature.properties;
function summary(r){const {uid,parcel_id,source,map_sheet,dataset_version}=props(r);return {uid,parcel_id,source,map_sheet,dataset_version};}
const fc=items=>({type:'FeatureCollection',features:items.map(r=>r.feature)});
function comparison(study,a,b,mode){
  const [x,y,X,Y]=a.rect,[u,v,U,V]=b.rect;
  const a2=(X-x)*(Y-y),b2=(U-u)*(V-v), ov=Math.max(0,Math.min(X,U)-Math.max(x,u))*Math.max(0,Math.min(Y,V)-Math.max(y,v));
  const unavailable=mode==='unavailable';
  return {study,comparison_type:'spatial_only',first:summary(a),second:summary(b),analysis_crs:unavailable?null:'EPSG:3857',
    metrics:unavailable?null:{area_a_m2:a2,area_b_m2:b2,overlap_m2:ov,a_only_m2:a2-ov,b_only_m2:b2-ov,difference_m2:a2+b2-2*ov},reason:unavailable?'analysis_crs_unverified':null};
}
function fixture(h,u){
  const p=u.pathname,q=u.searchParams;
  if(p==='/api/auth/options')return {managed_login:false,signup:false};
  if(p==='/api/me')return {user:h.signed?{username:'demonstration',display_name:'Fixture viewer',role:'viewer'}:null};
  assert.ok(h.signed,'Signed-out private data request');
  if(p==='/api/preferences')return {theme:'light',map_palette:'standard'};
  if(p==='/api/studies')return {items:studyRecords,default_study:WEST};
  if(p==='/api/search'){
    const items=active.map(props).filter(r=>(q.get('study')==='all'||q.get('study')===r.study)&&(!q.get('sheet')||q.get('sheet')===r.map_sheet)&&[r.parcel_id,r.uid].join(' ').toLowerCase().includes((q.get('q')||'').toLowerCase()));
    return {items,total:items.length};
  }
  if(p==='/api/gazetteer/tree')return {items:studyRecords.filter(s=>q.get('study')==='all'||s.key===q.get('study')).map(s=>({kind:'study',name:s.label,children:[{kind:'registration_area',name:'Sample district',children:
    [...new Set(active.filter(r=>props(r).study===s.key).map(r=>props(r).map_sheet))].map(sheet=>({study:s.key,kind:'source_unit',name:sheet,map_sheet:sheet,bbox:s.bbox_wgs84}))}]}))};
  const m=/^\/api\/studies\/([^/]+)\/(manifest|map|parcels|reference-options|references|compare)(?:\/([^/]+))?$/.exec(p);
  assert.ok(m,'Unknown API route');
  const [,key,route,uid]=m, study=studyRecords.find(s=>s.key===key);assert.ok(study,'Unknown case');
  const here=active.filter(r=>props(r).study===key), refs=archive.filter(r=>props(r).study===key);
  switch(route){
    case 'manifest':return {analysis_crs:'EPSG:3857',bbox_wgs84:study.bbox_wgs84};
    case 'map':return {parcels:fc(here),observations:fc([])};
    case 'parcels':return {study:key,feature:here.find(r=>id(r)===uid).feature,history:[]};
    case 'reference-options':{const r=here.find(r=>id(r)===q.get('active'));assert.ok(r);return {study:key,items:refs.filter(v=>['parcel_id','registration_area','map_sheet'].every(k=>props(r)[k]===props(v)[k])).map(summary),truncated:false};}
    case 'references':return {study:key,feature:refs.find(r=>id(r)===uid).feature};
    case 'compare':{const records=[...here,...refs],a=records.find(r=>id(r)===q.get('first')),b=records.find(r=>id(r)===q.get('second'));assert.ok(a&&b&&a!==b,'Wrong pair or scope');return comparison(key,a,b,h.mode);}
  }
}
async function context(browser,signed,mobile=false){
  const ctx=await browser.newContext({viewport:mobile?{width:390,height:844}:{width:1500,height:1120},deviceScaleFactor:1,isMobile:mobile,hasTouch:mobile,
    serviceWorkers:'block',locale:'en-US',timezoneId:'UTC',colorScheme:'light',reducedMotion:'reduce',acceptDownloads:false});
  const h={signed,ctx,mode:'numeric',gate:null,log:[],served:new Set(),pageErrors:[],consoleErrors:[],violations:[]};
  await ctx.routeWebSocket('**/*',ws=>{h.violations.push('Unexpected WebSocket');ws.close();});
  await ctx.route('**/*',async route=>{
    const r=route.request(),u=new URL(r.url());
    try{
      assert.equal(u.origin,origin,'External HTTP attempt');assert.equal(r.method(),'GET','Non-read request');
      if(u.pathname.startsWith('/api/')){
        h.log.push(u);const data=fixture(h,u), g=h.gate;
        if(g&&u.pathname===g.route){h.gate=null;g.started.resolve();await g.release.promise;}
        await route.fulfill({json:data,headers:{'Cache-Control':'no-store'}});return;
      }
      const file={'/workspace':'index.html','/signin':'signin.html'}[u.pathname]||/^\/static\/([\w.-]+)$/.exec(u.pathname)?.[1];
      assert.ok(file && assets.has(file),'Unrecognized static request');h.served.add(file);
      await route.fulfill({status:200,contentType:mime[path.extname(file)],body:assets.get(file).body,headers:{'Cache-Control':'no-store'}});
    }catch(e){h.violations.push(e.message);await route.abort('blockedbyclient').catch(()=>{});}
  }); // Deliberately no route.continue(), route.fetch() or HTTP server.
  const p=h.p=await ctx.newPage();p.setDefaultTimeout(5000);
  p.on('pageerror',e=>h.pageErrors.push(e.message));p.on('console',m=>{if(m.type()==='error')h.consoleErrors.push(m.text());});
  await p.goto(origin+'/workspace',{waitUntil:'commit'});
  if(signed){await p.locator('#results .result').first().waitFor();assert.ok(h.served.has('portal.js')&&h.served.has('portal.css')&&h.served.has('general.css'));}
  return h;
}
const button=(p,name)=>p.getByRole('button',{name,exact:true});
const desk=(p)=>p.getByRole('region',{name:'Outline comparison'});
const status=(p)=>desk(p).getByRole('status');
const slot=(p,index)=>desk(p).locator('dd').nth(index);
const choose=async(p,r)=>{await p.locator(`#results button[data-uid="${id(r)}"]`).click();await p.locator('#details h2').filter({hasText:props(r).parcel_id}).waitFor();};
const search=async(p,term)=>{await p.locator('#searchInput').fill(term);await p.locator('#searchInput').press('Enter');await p.waitForFunction(s=>document.querySelector('#results').getAttribute('aria-busy')==='false'&&[...document.querySelectorAll('#results .result')].some(x=>x.textContent.includes(s)),term);};
const waitText=(l,text)=>l.filter({hasText:text}).waitFor();
async function tabTo(p,l){await l.waitFor();for(let i=0;i<90;i++){if(await l.evaluate(e=>e===document.activeElement&&e.matches(':focus-visible')))return;await p.keyboard.press('Tab');}throw Error('Not reachable by Tab: '+l);}
async function activate(p,l){await tabTo(p,l);await p.keyboard.press('Enter');}
function clean(h){assert.deepEqual(h.violations,[],'All HTTP must be local, allowlisted, read-only and fixture-backed');assert.deepEqual(h.pageErrors,[],'Uncaught page errors');assert.deepEqual(h.consoleErrors,[],'Browser console errors');}
function lastCompare(h){const u=h.log.filter(u=>u.pathname.endsWith('/compare')).at(-1);return [u.pathname,u.searchParams.get('first'),u.searchParams.get('second')];}
async function noPair(p){await desk(p).waitFor();assert.deepEqual(await desk(p).locator('dd').allTextContents(),['Not selected','Not selected']);for(const name of ['Compare areas','Fit outlines','Clear pair'])assert.ok(await button(p,name).isDisabled());assert.equal(await desk(p).getByRole('table').count(),0);}
const nextMap=(p,key,accept=()=>true)=>p.waitForRequest(r=>{const u=new URL(r.url());return u.pathname===`/api/studies/${key}/map`&&u.searchParams.has('bbox')&&accept(u.searchParams.get('bbox').split(',').map(Number));},{timeout:5000}).then(r=>new URL(r.url()).searchParams.get('bbox').split(',').map(Number));
const inside=(box,pt)=>pt[0]>=box[0]&&pt[1]>=box[1]&&pt[0]<=box[2]&&pt[1]<=box[3];
async function desktop(browser){
  const h=await context(browser,true),p=h.p;
  try{
    // Follow native tab order from search through two distinct server-filtered result sets.
    await search(p,'Amber');await activate(p,p.locator('#results .result'));await noPair(p);
    await activate(p,button(p,'Set as A'));await waitText(slot(p,0),'Amber 17');assert.ok(await button(p,'Set as B').isDisabled());
    await search(p,'Blue');const [oldBox]=await Promise.all([nextMap(p,WEST,b=>!inside(b,ll(0,0))&&inside(b,ll(112,106))),activate(p,p.locator('#results .result'))]);await waitText(p.locator('#details h2'),'Blue 24');
    await activate(p,button(p,'Set as B'));assert.deepEqual(await desk(p).locator('dd').allTextContents(),['Amber 17 / Sheet Kite (active)','Blue 24 / Sheet Sable (active)']);
    await activate(p,button(p,'Compare areas'));const table=desk(p).getByRole('table');await table.waitFor();
    const labels=['Area of A','Area of B','Shared area','Only in A','Only in B','Total non-overlap'];
    assert.deepEqual(await table.locator('th').allTextContents(),labels);assert.deepEqual(await table.locator('td').allTextContents(),['8,100','2,800','1,152','6,948','1,648','8,596'].map(suffix));
    assert.deepEqual(lastCompare(h),[`/api/studies/${WEST}/compare`,id(A),id(B)]);assert.match(await table.innerText(),/EPSG:3857/);
    const newFit=nextMap(p,WEST);await activate(p,button(p,'Fit outlines'));const box=await newFit;
    const corners=[...A.feature.geometry.coordinates[0],...B.feature.geometry.coordinates[0]];
    assert.ok(!corners.every(pt=>inside(oldBox,pt)),'B-only extent should exclude part of A');assert.ok(corners.every(pt=>inside(box,pt)),'Fit must contain every vertex of both outlines');assert.ok(await p.locator('#map canvas').count(),'Real map canvas missing');
    pass('Keyboard pin A/B across different search responses, exact six numeric areas, pair order, fit expands map to contain both geometries.');
    await p.locator('#spatial').scrollIntoViewIfNeeded();await p.locator('#details').evaluate(n=>n.scrollTop=0);await p.evaluate(()=>document.fonts.ready);
    await p.locator('#spatial').screenshot({path:imgPath,animations:'disabled'});
    const src=desk(p).locator('summary').filter({hasText:'Source records used'});await activate(p,src);const provenance=await desk(p).locator('details[open]').innerText();for(const r of [A,B])assert.ok(provenance.includes(id(r))&&provenance.includes(props(r).map_sheet));
    h.mode='unavailable';await button(p,'Compare areas').click();await waitText(desk(p).locator('.comparisonMetrics'),'Analysis CRS could not be verified');assert.equal(await table.count(),0);assert.ok(!(await desk(p).locator('.comparisonMetrics').innerText()).includes('m²'));h.mode='numeric';
    pass('Source identities disclosed on request; unavailable reason replaces all numeric results (not zero).');
    await button(p,'Find archived outlines').click();await waitText(status(p),'Showing 2');const candidates=desk(p).getByRole('button',{name:/^Compare archive:/});assert.equal(await candidates.count(),2);assert.equal(h.log.filter(u=>u.pathname.includes('/references/')).length,0);
    await activate(p,candidates.nth(1));await waitText(status(p),'Comparison complete.');assert.deepEqual(lastCompare(h),[`/api/studies/${WEST}/compare`,id(B),id(R2)]);assert.deepEqual(h.log.filter(u=>u.pathname.includes('/references/')).map(u=>u.pathname),[`/api/studies/${WEST}/references/${id(R2)}`]);
    assert.match(await slot(p,1).innerText(),/\(archive\)/);assert.equal(await slot(p,1).getAttribute('title'),id(R2));assert.equal(await table.locator('td').nth(2).textContent(),'2,412 m²');
    await button(p,'Clear pair').click();await waitText(status(p),'Comparison cleared');await noPair(p);assert.equal(await candidates.count(),0);
    await search(p,'Amber');await choose(p,A);await button(p,'Find archived outlines').click();await waitText(status(p),'No archived candidate matches');assert.equal(await candidates.count(),0);
    pass('Two archive candidates; only the chosen second geometry fetched and compared; clear resets pair, metrics, candidates and fit; no-match archive has no selection.');
    await p.locator('#searchInput').fill('');await p.locator('#mapStudy').selectOption(EAST);await p.locator(`[data-uid="${id(C)}"]`).waitFor();
    await activate(p,button(p,'Gazetteer'));const filter=p.getByRole('searchbox',{name:'Filter by case, registration context or sheet'});await tabTo(p,filter);await waitText(p.locator('#gazMatches'),'1 matching source unit');
    await p.locator('#mapStudy').selectOption(WEST);await waitText(p.locator('#gazMatches'),'2 matching source units');const reqs=h.log.filter(u=>u.pathname==='/api/gazetteer/tree').length;
    await tabTo(p,filter);await p.keyboard.type('sAmPle KITE');await waitText(p.locator('#gazMatches'),'1 matching source unit');assert.equal(await p.locator('#gazetteerTree details:not([open])').count(),0);assert.ok(!(await p.locator('#gazetteerTree').innerText()).includes('Sable'));
    await filter.fill('not-a-fixture-sheet');await waitText(p.locator('#gazMatches'),'No matching source units');assert.equal(await p.locator('#gazetteerTree summary').count(),0);
    await filter.fill('');await waitText(p.locator('#gazMatches'),'2 matching source units');assert.equal(h.log.filter(u=>u.pathname==='/api/gazetteer/tree').length,reqs);
    await filter.fill('Kite');await activate(p,button(p,'Locate linked parcels'));await p.locator('#searchPane').waitFor();assert.equal(await p.locator('#sheetFilter').inputValue(),'Sheet Kite');assert.deepEqual(await p.locator('#results .result').evaluateAll(bs=>bs.map(b=>b.dataset.uid)),[id(A)]);
    pass('Gazetteer respects case/context/sheet, filters locally, opens only matching branches, reports empty state, restores after clear and locates linked parcels via keyboard.');clean(h);
  }finally{await h.ctx.close();}
}
async function staleCase(browser,lateDelivery){
  const h=await context(browser,true),p=h.p,g={route:`/api/studies/${WEST}/compare`,started:deferred(),release:deferred()};
  try{
    await choose(p,A);await button(p,'Set as A').click();await choose(p,B);await button(p,'Set as B').click();
    // Instrument *one* fetch in this isolated context only. Normal run forwards the exact init.
    // Second run simulates a transport that delivers after cancellation. No DOM/app code is replaced.
    await p.evaluate(({route,late})=>{
      const originalFetch=window.fetch;window.__race={aborted:false,read:false,rejected:false};
      window.fetch=async function(input,init){if(new URL(input,location.href).pathname!==route)return originalFetch.call(this,input,init);
        window.fetch=originalFetch;init.signal.addEventListener('abort',()=>window.__race.aborted=true,{once:true});
        try{const response=await originalFetch.call(this,input,late?{...init,signal:undefined}:init);const read=response.json.bind(response);
          response.json=async()=>{const payload=await read();window.__race.read=true;return payload;};return response;
        }catch(e){window.__race.rejected=e.name==='AbortError';throw e;}
      };
    },{route:g.route,late:lateDelivery});h.gate=g;
    await button(p,'Compare areas').click();await bounded(g.started.promise,'Comparison never reached the delayed fixture');await waitText(status(p),'Measuring');
    await p.locator('#mapStudy').selectOption(EAST);await choose(p,C);await noPair(p);await button(p,'Set as A').click();await choose(p,D);await button(p,'Set as B').click();await button(p,'Compare areas').click();await waitText(status(p),'Comparison complete');
    const contents=await desk(p).innerText();assert.match(contents,/900 m²/);g.release.resolve();
    await p.waitForFunction(late=>window.__race.aborted && (late?window.__race.read:window.__race.rejected),lateDelivery);
    await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));assert.equal(await desk(p).innerText(),contents);assert.deepEqual(await desk(p).locator('dd').allTextContents(),['Coral 31 / Sheet Finch (active)','Lime 46 / Sheet Finch (active)']);clean(h);
    pass(lateDelivery?'Case switch: intentionally late old response read after new case completed; new values, status and selected IDs unchanged.':'Case switch: native fetch aborted while comparison pending; new case resets and computes independently.');
  }finally{g.release.resolve();await h.ctx.close();}
}
async function failedSwitch(browser){const h=await context(browser,true),p=h.p;try{await p.route('**/api/feedback',r=>r.fulfill({json:{items:[]}}));await choose(p,A);await button(p,'Submit linked feedback').click();assert.equal(await p.locator('#feedbackUid').inputValue(),id(A));assert.ok((await p.locator('#feedbackEvidence').inputValue()).includes(id(A)));await p.locator('#feedbackStudy').selectOption(EAST);assert.equal(await p.locator('#feedbackUid').inputValue(),'');assert.equal(await p.locator('#feedbackEvidence').inputValue(),'');await button(p,'Parcels').click();await p.locator('#eoInfo').evaluate(n=>n.textContent='Previous EO');await p.route('**/api/studies/'+EAST+'/manifest',r=>r.fulfill({status:503,json:{detail:'Case temporarily unavailable.'}}));await p.locator('#mapStudy').selectOption(EAST);await p.locator('#notice').filter({hasText:'Case temporarily unavailable'}).waitFor();assert.equal(await p.locator('#results .result').count(),0);assert.equal(await p.locator('#eoInfo').textContent(),'');assert.equal(await p.locator('#mapCrs').textContent(),'');assert.equal(await p.locator('.comparisonDesk').count(),0);assert.ok(await p.locator('#next').isDisabled());pass('Failed case switch clears old results, EO label, CRS and comparison; feedback case switch clears linked evidence and UID.');}finally{await h.ctx.close();}}
async function mobile(browser){
  const h=await context(browser,true,true),p=h.p;
  try{
    await p.locator(`[data-uid="${id(A)}"]`).tap();await button(p,'Set as A').tap();await p.locator(`[data-uid="${id(B)}"]`).tap();await button(p,'Set as B').tap();await button(p,'Compare areas').tap();await waitText(status(p),'Comparison complete');
    await button(p,'Fit outlines').tap();await button(p,'Find archived outlines').tap();await waitText(status(p),'Showing 2');
    for(const width of [390,320]){
      await p.setViewportSize({width,height:844});await p.evaluate(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok))));
      const layout=await p.evaluate(()=>{const box=n=>{const r=n.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height};};
        return {viewport:document.documentElement.clientWidth,extent:document.documentElement.scrollWidth,aside:box(document.querySelector('#sidebar')),map:box(document.querySelector('#map')),details:box(document.querySelector('#details')),controls:[...document.querySelectorAll('.comparisonDesk button,.comparisonDesk table')].map(box)};});
      assert.equal(layout.viewport,width,`${width}px viewport actual width`);assert.ok(layout.extent<=width+1,`${width}px root overflows to ${layout.extent}px`);
      assert.ok(layout.aside.bottom<=layout.map.top&&layout.map.bottom<=layout.details.top&&layout.map.height>=280,'Mobile map, list or details overlap');
      assert.ok(layout.controls.every(b=>b.left>=-1&&b.right<=width+1&&b.width>0&&b.height>=24),'Mobile comparison controls or metrics clipped');
    }
    await desk(p).getByRole('button',{name:/Sketch two/}).tap();await waitText(status(p),'Comparison complete');assert.equal(await slot(p,1).getAttribute('title'),id(R2));await button(p,'Clear pair').tap();await noPair(p);clean(h);
    pass('390px and 320px mobile layout; stacked map, results and details, no page or comparison overflow; touch comparison, fit, archive and clear.');
  }finally{await h.ctx.close();}
}
async function signedOut(browser){
  const h=await context(browser,false),p=h.p;
  try{
    await p.waitForURL(origin+'/signin');await p.locator('#loginUsername').waitFor();await p.waitForLoadState('networkidle'); // Includes the 350ms deferred map refresh window.
    assert.equal(await p.locator('#details,.comparisonDesk,#results').count(),0);const keys=h.log.map(u=>u.pathname);assert.ok(keys.includes('/api/me'));assert.deepEqual([...new Set(keys)].sort(),['/api/auth/options','/api/me']);clean(h);
    pass('Cold signed-out workspace redirects to actual sign-in page: only /api/me and /api/auth/options called; zero private-data calls.');
  }finally{await h.ctx.close();}
}
(async()=>{
  const browser=await pw.launch({headless:true,executablePath:await chromium.executablePath(),args:[...chromium.args.filter(a=>!['--single-process','--disable-web-security','--allow-running-insecure-content','--disable-site-isolation-trials'].includes(a)&&!a.startsWith('--disable-features=')),'--disable-background-networking','--dns-prefetch-disable','--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://127.0.0.1:9','--proxy-bypass-list=<-loopback>']});
  try{
    console.log('Offline fixture-only browser verification; Chromium '+browser.version()+', playwright-core '+require(path.join(mods,'playwright-core/package.json')).version);
    for(const n of ['index.html','portal.js','portal.css','general.css'])console.log(`SHA256 ${n} ${digest(assets.get(n).body)}`);
    const cases=[['failed switch and feedback reset',failedSwitch],['desktop',desktop],['native stale response',b=>staleCase(b,false)],['late stale response',b=>staleCase(b,true)],['mobile',mobile],['signed out',signedOut]];
    for(const [name,run] of cases){try{await run(browser);}catch(e){console.error(`FAIL ${name}: ${e.stack}`);process.exitCode=1;}}
    if(!process.exitCode){pass('No page errors, console errors, non-fixture requests or external HTTP attempts in any context.');console.log('SHA256 workspace-example.png '+digest(fs.readFileSync(imgPath)));}
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
