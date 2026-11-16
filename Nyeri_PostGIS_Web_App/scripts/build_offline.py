"""Build a self-contained, read-only app from current source data and the current UI."""
import argparse, base64, json
from collections import defaultdict
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__); parser.add_argument('--root', type=Path, required=True)
    args = parser.parse_args(); root = args.root; data = root / 'data'
    read = lambda name: json.loads((data / name).read_text(encoding='utf-8'))
    status = read('eo/status.json'); eo = {'status': status, 'layers': read('eo/layers.json'),
        'metrics': status.get('metrics', {}), 'parcel_signals': read('eo/parcel_signals.json')}
    parcels = read('parcels.geojson'); observations = read('observations.geojson')
    history, obs = defaultdict(list), defaultdict(list)
    for event in read('lineage.json')['events']: history[event['uid']].append(event)
    for feature in observations['features']:
        p = feature['properties']; obs[p.get('nearest_parcel_uid')].append(p)
    files = {'summary.json': 'evidence/summary.json', 'source_eo_adequacy.csv': 'evidence/source_eo_adequacy.csv',
        'reference_review_template.csv': 'reference_validation/reference_review_template.csv', 'validation_result.json': 'reference_validation/validation_result.json'}
    integrations = {'items': [
        {'id': 'ecitizen', 'name': 'eCitizen', 'state': 'disabled', 'detail': 'No government, registry or payment actions are configured.'},
        {'id': 'geonames', 'name': 'GeoNames', 'state': 'not_configured', 'detail': 'Source-derived local gazetteer only.'},
        {'id': 'geoserver', 'name': 'GeoServer', 'state': 'optional_deployment_supplied', 'detail': 'Not connected or integration-tested.'},
        {'id': 'postgis', 'name': 'PostGIS', 'state': 'optional_deployment_supplied', 'detail': 'Local spatial files and separate SQLite remain the working mode.'}]}
    responses = {'/api/health': {'status': 'ok', 'mode': 'read-only offline snapshot', 'case_study': read('manifest.json')['case_study']},
        '/api/manifest': read('manifest.json'), '/api/map': {'parcels': parcels, 'observations': observations},
        '/api/gazetteer': read('gazetteer.json'), '/api/methodology': read('methodology.json'), '/api/eo': eo,
        '/api/me': {'user': None, 'csrf_token': None}, '/api/integrations': integrations,
        '/api/evidence': {'summary': read('evidence/summary.json'), 'validation': read('reference_validation/validation_result.json'), 'stale_inputs': [], 'files': list(files)}}
    # Verify the report's source identity at snapshot build time.
    import hashlib
    required = {'manifest.json', 'parcels.geojson', 'observations.geojson', 'lineage.json', 'eo/parcel_signals.json', 'eo/status.json'}
    if set(responses['/api/evidence']['summary'].get('source_hashes', {})) != required: raise ValueError('Incomplete evidence provenance')
    if responses['/api/evidence']['validation'].get('input_observations_sha256') != hashlib.sha256((data/'observations.geojson').read_bytes()).hexdigest(): raise ValueError('Validation belongs to a different observation snapshot')
    for name, expected in responses['/api/evidence']['summary']['source_hashes'].items():
        if hashlib.sha256((data / name).read_bytes()).hexdigest() != expected: raise ValueError('Stale evidence report: ' + name)
    assets = {layer['image']: 'data:image/png;base64,' + base64.b64encode((data/'eo'/layer['image']).read_bytes()).decode('ascii') for layer in eo['layers']['layers']}
    downloads = {name: base64.b64encode((data / path).read_bytes()).decode('ascii') for name, path in files.items()}
    snapshot = {'responses': responses, 'history': history, 'observations': obs, 'assets': assets, 'downloads': downloads}
    packed = json.dumps(snapshot, ensure_ascii=True, separators=(',', ':'), allow_nan=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    adapter = r'''
window.NYERI_PREVIEW_ASSETS=SNAPSHOT.assets;
window.fetch=async function(input,options={}){
 const u=new URL(typeof input==='string'?input:input.url,'http://127.0.0.1/');let value;
 const reply=(data,status=200)=>new Response(JSON.stringify(data),{status,headers:{'Content-Type':'application/json'}});
 if((options.method||'GET').toUpperCase()!=='GET')return reply({detail:'Offline mode is read-only. Start the local system for saved review actions.'},405);
 if(u.pathname==='/api/requests')return reply({detail:'Saved reviews require the running local application.'},401);
 if(u.pathname.startsWith('/api/parcels/')){const uid=decodeURIComponent(u.pathname.slice('/api/parcels/'.length));const feature=SNAPSHOT.responses['/api/map'].parcels.features.find(f=>f.properties.uid===uid);if(feature)value={feature,observations:SNAPSHOT.observations[uid]||[],eo_signal:SNAPSHOT.responses['/api/eo'].parcel_signals.by_uid[uid]||null,history:SNAPSHOT.history[uid]||[]};}
 else if(u.pathname==='/api/gazetteer'){const q=(u.searchParams.get('q')||'').toLowerCase();const all=SNAPSHOT.responses[u.pathname];value={...all,entities:all.entities.filter(e=>!q||JSON.stringify(e).toLowerCase().includes(q))};}
 else value=SNAPSHOT.responses[u.pathname];return reply(value===undefined?{detail:'Unavailable in the offline snapshot.'}:value,value===undefined?404:200);
};
document.addEventListener('click',event=>{
 const a=event.target.closest('a[download]');if(!a)return;const href=a.getAttribute('href');if(!href||!href.startsWith('/api/'))return;event.preventDefault();
 const filename=decodeURIComponent(href.split('/').pop()),encoded=href.startsWith('/api/evidence/files/')?SNAPSHOT.downloads[filename]:SNAPSHOT.assets[filename]?.split(',')[1];
 if(!encoded){document.getElementById('globalNotice').hidden=false;document.getElementById('globalMessage').textContent='This analytical file is in the complete package under data/eo. Use the running local application for its download. All map overlays are embedded here.';return;}
 const bytes=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0)),url=URL.createObjectURL(new Blob([bytes]));const link=document.createElement('a');link.href=url;link.download=filename;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
});
'''
    html = (root / 'web/index.html').read_text(encoding='utf-8')
    html = html.replace('<script>', '<script>\nconst SNAPSHOT=' + packed + ';\n' + adapter + '\n</script>\n<script>', 1)
    html = html.replace('image.src=`/api/eo/assets/${encodeURIComponent(filename)}`;', 'image.src=window.NYERI_PREVIEW_ASSETS[filename];')
    banner = '<div class="notice info" id="offlineBanner">Offline research app. Maps, EO overlays, gazetteer and evidence files work without installation. Saved reviews and sign-in require “Start local system.cmd”. This snapshot does not refresh automatically.</div>'
    html = html.replace('<main id="workspaceMain"', banner + '<main id="workspaceMain"')
    (root / 'Open offline app.html').write_text(html, encoding='utf-8')
    print('Built offline app:', len(html), 'characters; embedded layers:', len(assets))


if __name__ == '__main__': main()
