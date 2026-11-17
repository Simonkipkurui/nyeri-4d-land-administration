"""Bounded, checkpointed Planetary Computer EO pipeline. Run this trusted script with -I.

No cadastral/RTK labels are used. Inputs are read-only. All outputs are under data/eo.
Use --stage catalogue, acquire, composite, signals, overlays, model or all.
Acquisition can be resumed one scene at a time with --epoch and --scene-index.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import re
import sys
import warnings
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import numpy as np
import planetary_computer as pc
import pystac
import pystac_client
import rasterio
import requests
from PIL import Image
from pyproj import CRS, Transformer
from pystac_client.stac_api_io import StacApiIO
from rasterio.features import geometry_mask
from rasterio.transform import from_origin, from_bounds, array_bounds
from rasterio.warp import reproject, transform_bounds, Resampling
from rasterio.windows import Window, from_bounds as window_from_bounds
from scipy.ndimage import binary_dilation
from shapely.geometry import shape, mapping
from shapely.ops import transform as geometry_transform, unary_union

PC_STAC = 'https://planetarycomputer.microsoft.com/api/stac/v1'
_TOKEN_CACHE = {}  # memory only; never serialized


def bounded_sign(href):
    """Official PC SAS endpoint with finite request timeout (SDK 1.0 defaults lack it)."""
    from urllib3.util.retry import Retry
    p = urlsplit(href)
    if p.scheme != 'https' or not p.netloc.endswith('.blob.core.windows.net'):
        raise ValueError('Expected an HTTPS Azure COG asset from the permitted Planetary Computer catalogue')
    account = p.netloc.split('.')[0]
    container = p.path.strip('/').split('/')[0]
    if not re.fullmatch(r'[a-z0-9-]+',account) or not re.fullmatch(r'[a-z0-9-]+',container):
        raise ValueError('Unexpected Azure asset account/container')
    key=(account,container)
    token=_TOKEN_CACHE.get(key)
    if token is None or token.ttl()<60:
        with requests.Session() as session:
            session.mount('https://',requests.adapters.HTTPAdapter(max_retries=Retry(total=1,backoff_factor=.2,
                          status_forcelist=[429,500,502,503,504])))
            response=session.get(f'https://planetarycomputer.microsoft.com/api/sas/v1/token/{account}/{container}',timeout=(15,35))
            response.raise_for_status()
            try:
                token=pc.sas.SASToken(**response.json())
            except Exception:
                raise ValueError('Official signer returned an invalid token response; payload withheld') from None
        _TOKEN_CACHE[key]=token
    return token.sign(unsigned(href)).href


BANDS = ('B02', 'B03', 'B04', 'B08')
BAND_IDS = {'B02': '1', 'B03': '2', 'B04': '3', 'B08': '7'}
EPOCHS = {'2020': ['2020-01-01T00:00:00Z', '2020-03-31T23:59:59Z'],
          '2025': ['2025-01-01T00:00:00Z', '2025-03-31T23:59:59Z']}
MIN_OBSERVATIONS = 2
NDVI_THRESHOLD = 0.20
MIN_PARCEL_PIXELS = 9
MIN_PARCEL_COVERAGE = 0.70
CLEAR_SCL = (4, 5, 6)
NODATA = -9999.0
ALGORITHM = 'eo-v1-metadata-baseline-scl456-buffer20m-min2'
DISCLAIMER = ('Exploratory EO candidates, not legal boundary changes, cadastral accuracy, '
              'or independent validation. Sentinel 10m pixels cannot determine legal boundaries.')


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write_json(path, data):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, indent=2, allow_nan=False), encoding='utf-8')
    tmp.replace(path)


def unsigned(url):
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path, '', ''))


def safe_error(exc):
    # GDAL exceptions sometimes contain their signed request URL. Never persist SAS tokens.
    return re.sub(r'https?://[^\s\"\'<>]+', lambda m: unsigned(m.group(0)), str(exc))[:2000]


def client():
    return pystac_client.Client.open(PC_STAC, stac_io=StacApiIO(timeout=35, max_retries=1))


class Context:
    def __init__(self, data_dir):
        self.data = Path(data_dir).resolve()
        self.out = self.data / 'eo'
        self.out.mkdir(parents=True, exist_ok=True)
        self.manifest = read_json(self.data / 'manifest.json')
        self.crs = self.manifest['analysis_crs']
        crs = CRS.from_user_input(self.crs)
        if not crs.is_projected or crs.axis_info[0].unit_name != 'metre':
            raise ValueError('Manifest analysis_crs must be projected in metres')
        aoi = read_json(self.data / 'analysis_aoi.geojson')
        self.aoi_wgs = unary_union([shape(f['geometry']) for f in aoi['features']])
        tx = Transformer.from_crs('EPSG:4326', self.crs, always_xy=True)
        self.aoi = geometry_transform(tx.transform, self.aoi_wgs)
        x0, y0, x1, y1 = self.aoi.bounds
        x0, y0 = math.floor(x0 / 10) * 10, math.floor(y0 / 10) * 10
        x1, y1 = math.ceil(x1 / 10) * 10, math.ceil(y1 / 10) * 10
        self.width, self.height = round((x1-x0)/10), round((y1-y0)/10)
        if self.width * self.height > 2_000_000:
            raise ValueError('AOI exceeds bounded demo grid limit of 2,000,000 pixels; tile explicitly')
        self.transform = from_origin(x0, y1, 10, 10)
        self.bounds = [x0, y0, x1, y1]
        self.mask = geometry_mask([mapping(self.aoi)], (self.height, self.width), self.transform,
                                  invert=True, all_touched=False)
        self.input_hashes = {n: sha(self.data/n) for n in
                             ['manifest.json', 'analysis_aoi.geojson', 'parcels.geojson']}
        self.signature = hashlib.sha256(json.dumps([self.input_hashes, ALGORITHM], sort_keys=True).encode()).hexdigest()
        self.grid = {'crs': self.crs, 'resolution_m': 10, 'bounds': self.bounds,
                     'width': self.width, 'height': self.height, 'transform': list(self.transform)[:6],
                     'aoi_center_pixels': int(self.mask.sum()), 'source_aoi_bbox_wgs84': list(self.aoi_wgs.bounds),
                     'signature': self.signature, 'input_sha256': self.input_hashes,
                     'algorithm': ALGORITHM, 'note': 'Exact input AOI; grid envelope snapped outward to 10m. Pixel-centre AOI mask.'}
        gp = self.out/'grid.json'
        if gp.exists() and read_json(gp)['signature'] != self.signature:
            raise ValueError('Existing EO checkpoint belongs to different inputs/algorithm. Use a fresh case data directory.')
        write_json(gp, self.grid)
        if not (self.out/'status.json').exists():
            write_json(self.out/'status.json', {'state':'not_run', 'summary':'EO not yet run', 'epochs':[],
                       'warnings':[], 'files':[], 'metrics':{}, 'retrieved_at':None})
        if not (self.out/'layers.json').exists():
            write_json(self.out/'layers.json', {'layers':[], 'notes':[DISCLAIMER]})
        if not (self.out/'parcel_signals.json').exists():
            write_json(self.out/'parcel_signals.json', {'by_uid':{}, 'notes':['Not yet calculated.']})


def catalogue(ctx, n=3, expansion_reason=None):
    if not 3 <= n <= 6:
        raise ValueError('Select 3–6 scenes per epoch; expansion beyond initial three needs a recorded rationale')
    if n > 3 and not expansion_reason:
        raise ValueError('Expansion beyond initial three requires --expansion-reason documenting local coverage need')
    result = {'signature':ctx.signature, 'source':PC_STAC, 'retrieved_at':now(), 'expansion_reason':expansion_reason,
              'requested_windows':EPOCHS, 'selection':'Lowest tile cloud cover; one encoding family per epoch; unique acquisitions.',
              'initial_scene_limit':n, 'epochs':{}}
    c = client()
    for epoch, dates in EPOCHS.items():
        items = list(c.search(collections=['sentinel-2-l2a'], intersects=mapping(ctx.aoi_wgs),
                              datetime='/'.join(dates), limit=100, max_items=500).items())
        # Prefer a single baseline family (pre-04 or >=04) per epoch, never date-only harmonization.
        families = {}
        for item in items:
            baseline = item.properties.get('s2:processing_baseline')
            if baseline is None:
                continue
            family = 'offset' if float(baseline) >= 4 else 'legacy'
            families.setdefault(family, []).append(item)
        if not families:
            raise ValueError(f'No usable metadata-bearing Sentinel items for {epoch}')
        family = max(families, key=lambda k: len(families[k]))
        pool = sorted(families[family], key=lambda x:(x.properties.get('eo:cloud_cover',100),x.id))
        chosen, seen = [], set()
        for item in pool:
            unique = (item.properties['datetime'], item.properties.get('s2:mgrs_tile', item.id.split('_T')[-1][:5]))
            if unique in seen:
                continue
            seen.add(unique)
            d = item.to_dict()
            for a in d['assets'].values(): a['href'] = unsigned(a['href'])
            for link in d['links']:
                if 'href' in link: link['href'] = unsigned(link['href'])
            fn = f'scene_{epoch}_{len(chosen):02d}_item.json'
            write_json(ctx.out/fn, d)
            chosen.append({'item_id':item.id, 'item_file':fn, 'date':item.properties['datetime'],
                           'tile_cloud_cover_percent':item.properties.get('eo:cloud_cover'),
                           'processing_baseline':item.properties['s2:processing_baseline']})
            if len(chosen) == n: break
        if len(chosen) < 2:
            raise ValueError(f'Fewer than two usable acquisitions for {epoch}')
        result['epochs'][epoch] = {'requested_range':dates, 'catalogue_count':len(items),
                                   'encoding_family':family, 'selected':chosen}
    write_json(ctx.out/'selection.json', result)
    print('Catalogue saved', {e:[i['date'] for i in v['selected']] for e,v in result['epochs'].items()}, flush=True)


def radiometry_from_xml(item_baseline, product_xml):
    root = ET.fromstring(product_xml)
    elements = list(root.iter())
    def tag(e): return e.tag.rsplit('}',1)[-1]
    baselines = [e.text.strip() for e in elements if tag(e) == 'PROCESSING_BASELINE']
    if len(set(baselines)) != 1 or float(baselines[0]) != float(item_baseline):
        raise ValueError('Product and STAC processing baseline mismatch/missing')
    quant = [float(e.text) for e in elements if tag(e) == 'BOA_QUANTIFICATION_VALUE']
    if len(set(quant)) != 1 or quant[0] <= 0:
        raise ValueError('Missing/ambiguous BOA quantification metadata')
    offsets = {e.attrib['band_id']: float(e.text) for e in elements if tag(e) == 'BOA_ADD_OFFSET'}
    modern = float(item_baseline) >= 4
    if modern and any(BAND_IDS[b] not in offsets for b in BANDS):
        raise ValueError('Modern baseline without per-band BOA_ADD_OFFSET; refusing acquisition-date fallback')
    selected = {b: offsets.get(BAND_IDS[b], 0.0) for b in BANDS}
    if not modern and any(v != 0 for v in selected.values()):
        raise ValueError('Unexpected additive offsets for legacy baseline')
    return {'processing_baseline':item_baseline, 'product_baseline':baselines[0],
            'quantification':quant[0], 'add_offsets_dn':selected,
            'method':'Mask original DN nodata, max(DN + product BOA_ADD_OFFSET, 0) / BOA_QUANTIFICATION_VALUE.',
            'negative_reflectance':'Clipped to zero to match legacy baseline convention',
            'verified_from':'STAC baseline checked against SAFE product XML; not acquisition date'}


def harmonize(raw, offset, quantification, nodata=0):
    raw = np.asarray(raw)
    valid = np.isfinite(raw) & (raw != nodata)
    result = np.maximum(raw.astype('float32') + offset, 0) / quantification
    result[~valid] = np.nan
    return result


def bounded_read(href, ctx, categorical=False):
    """Read a padded AOI window only, then warp that small array to the declared grid."""
    signed = bounded_sign(href)  # ephemeral; never returned or logged
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', CPL_VSIL_CURL_ALLOWED_EXTENSIONS='.tif,.tiff',
                      GDAL_HTTP_TIMEOUT='35', GDAL_HTTP_CONNECTTIMEOUT='15', GDAL_HTTP_MAX_RETRY='1',
                      GDAL_HTTP_RETRY_DELAY='1', VSI_CACHE=False, GDAL_CACHEMAX=64):
        with rasterio.open(signed) as src:
            bb = transform_bounds(ctx.crs, src.crs, *ctx.bounds, densify_pts=21)
            win = window_from_bounds(*bb, src.transform)
            x0, y0 = max(0, math.floor(win.col_off)-3), max(0, math.floor(win.row_off)-3)
            x1, y1 = min(src.width, math.ceil(win.col_off+win.width)+3), min(src.height, math.ceil(win.row_off+win.height)+3)
            if x1 <= x0 or y1 <= y0:
                raise ValueError('COG does not intersect AOI')
            if (x1-x0)*(y1-y0) > 3_000_000:
                raise ValueError('Source COG window exceeds bounded read guard')
            w = Window(x0,y0,x1-x0,y1-y0)
            raw = src.read(1, window=w)
            dest = np.zeros((ctx.height,ctx.width),dtype='uint8' if categorical else 'float32')
            reproject(raw,dest,src_transform=src.window_transform(w),src_crs=src.crs,
                      src_nodata=src.nodata if src.nodata is not None else 0,
                      dst_transform=ctx.transform,dst_crs=ctx.crs,dst_nodata=0,
                      resampling=Resampling.nearest if categorical else Resampling.bilinear,
                      num_threads=1)
            info = {'source_url':unsigned(href),'source_crs':str(src.crs),
                    'source_resolution':list(src.res),'source_nodata':src.nodata,
                    'source_full_shape':[src.height,src.width],
                    'read_window':[x0,y0,x1-x0,y1-y0],
                    'resampling':'nearest' if categorical else 'bilinear'}
    return dest,info


def clear_mask(scl, bands, aoi_mask, buffer_pixels=2):
    bad = ~np.isin(scl,CLEAR_SCL)
    if buffer_pixels:
        bad = binary_dilation(bad, iterations=buffer_pixels)
    return ~bad & np.all(np.isfinite(bands),axis=0) & aoi_mask


def acquire(ctx, epoch, scene_index):
    selection = read_json(ctx.out/'selection.json')
    if selection['signature'] != ctx.signature: raise ValueError('Stale selection')
    if scene_index < 0 or scene_index >= len(selection['epochs'][epoch]['selected']):
        raise ValueError('Scene index outside selected catalogue range')
    selected = selection['epochs'][epoch]['selected'][scene_index]
    stem = f'scene_{epoch}_{scene_index:02d}'
    if (ctx.out/(stem+'.npz')).exists() and (ctx.out/(stem+'_quality.json')).exists():
        q = read_json(ctx.out/(stem+'_quality.json'))
        if q['signature'] == ctx.signature and q['item_id'] == selected['item_id']:
            print(stem,'checkpoint reused',flush=True);return
    item = pystac.Item.from_dict(read_json(ctx.out/selected['item_file']))
    xml_url = item.assets['product-metadata'].href
    r = requests.get(bounded_sign(xml_url), timeout=(15,35)); r.raise_for_status()
    rad = radiometry_from_xml(item.properties['s2:processing_baseline'],r.content)
    (ctx.out/(stem+'_product.xml')).write_bytes(r.content)
    scl,scl_info = bounded_read(item.assets['SCL'].href,ctx,categorical=True)
    arrays,read_info = [], {'SCL':scl_info}
    for b in BANDS:
        print('Read AOI',epoch,scene_index,b,flush=True)
        raw,info = bounded_read(item.assets[b].href,ctx)
        arrays.append(harmonize(raw,rad['add_offsets_dn'][b],rad['quantification']))
        read_info[b] = info
    bands = np.stack(arrays)
    valid = clear_mask(scl,bands,ctx.mask)
    bands[:,~valid] = np.nan
    quality = {**selected,'signature':ctx.signature,'retrieved_at':now(),'radiometry':rad,
               'product_metadata_url':unsigned(xml_url),'product_metadata_sha256':sha(ctx.out/(stem+'_product.xml')),
               'window_reads':read_info, 'aoi_pixels':int(ctx.mask.sum()),'clear_pixels':int(valid.sum()),
               'clear_fraction':float(valid.sum()/ctx.mask.sum()),
               'scl_classes_aoi':{str(k):int(v) for k,v in zip(*np.unique(scl[ctx.mask],return_counts=True))},
               'scl_allowed':list(CLEAR_SCL),'excluded_mask_buffer_m':20,
               'reflectance_clear_percentiles':{b:np.nanpercentile(bands[i],[1,50,99]).tolist() if valid.any() else None for i,b in enumerate(BANDS)}}
    np.savez_compressed(ctx.out/(stem+'.npz'),reflectance=bands,valid=valid,scl=scl)
    write_json(ctx.out/(stem+'_quality.json'),quality)
    print(stem,'clear_fraction',quality['clear_fraction'],flush=True)


def composite_arrays(arrays, min_observations=MIN_OBSERVATIONS):
    stack = np.stack(arrays)
    common = np.all(np.isfinite(stack),axis=1)
    count = common.sum(axis=0).astype('uint8')
    stack = np.where(common[:,None,:,:],stack,np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore',RuntimeWarning)
        med = np.nanmedian(stack,axis=0)
    med[:,count < min_observations] = np.nan
    return med,count


def tif(ctx, filename, arrays, descriptions=None, nodata=NODATA):
    a = np.asarray(arrays)
    if a.ndim==2:a=a[None]
    data = np.where(np.isfinite(a),a,nodata)
    if a.dtype.kind=='f':data=data.astype('float32')
    else:data=data.astype(a.dtype)
    with rasterio.open(ctx.out/filename,'w',driver='GTiff',width=ctx.width,height=ctx.height,count=len(a),
                       dtype=data.dtype,crs=ctx.crs,transform=ctx.transform,nodata=nodata,
                       compress='deflate',tiled=True,blockxsize=256,blockysize=256) as dst:
        dst.write(data)
        dst.update_tags(algorithm=ALGORITHM,signature=ctx.signature,interpretation=DISCLAIMER)
        if descriptions:
            for i,d in enumerate(descriptions,1):dst.set_band_description(i,d)


def composite(ctx,epoch):
    s = read_json(ctx.out/'selection.json')['epochs'][epoch]
    arrays,quality=[],[]
    for i,_ in enumerate(s['selected']):
        stem=f'scene_{epoch}_{i:02d}'
        if not (ctx.out/(stem+'.npz')).exists():continue
        q=read_json(ctx.out/(stem+'_quality.json'))
        if q['signature']!=ctx.signature or q['item_id']!=s['selected'][i]['item_id']:
            raise ValueError('Stale scene checkpoint: reacquire current selection')
        with np.load(ctx.out/(stem+'.npz'),allow_pickle=False) as z:arrays.append(z['reflectance'])
        quality.append(q)
    if len(arrays)<2:raise ValueError(f'Need >=2 completed scene checkpoints for {epoch}')
    med,count=composite_arrays(arrays)
    ndvi=features(med)[4]
    np.savez_compressed(ctx.out/f'composite_{epoch}.npz',reflectance=med,count=count,ndvi=ndvi)
    tif(ctx,f'composite_{epoch}.tif',med,list(BANDS))
    # 255, not zero, is outside-AOI nodata; zero legitimately means no clear observations.
    tif(ctx,f'coverage_{epoch}.tif',np.where(ctx.mask,count,255).astype('uint8'),['clear_scene_count'],nodata=255)
    tif(ctx,f'ndvi_{epoch}.tif',ndvi,['NDVI'])
    valid=np.all(np.isfinite(med),axis=0)&ctx.mask
    report={'epoch':epoch,'requested_range':EPOCHS[epoch], 'actual_dates':[q['date'] for q in quality],
            'scene_count':len(quality),'scene_clear_fractions':[q['clear_fraction'] for q in quality],
            'processing_baselines':[q['processing_baseline'] for q in quality],
            'aoi_pixels':int(ctx.mask.sum()),'minimum_clear_observations':MIN_OBSERVATIONS,
            'valid_pixels':int(valid.sum()),'coverage_fraction':float(valid.sum()/ctx.mask.sum()),
            'at_least_one_clear_fraction':float(((count>=1)&ctx.mask).sum()/ctx.mask.sum()),
            'clear_count_histogram':{str(k):int(v) for k,v in zip(*np.unique(count[ctx.mask],return_counts=True))},
            'composite_method':'Per-band median of common valid clear observations; >=2 clear dates required.',
            'expansion_needed':bool(valid.sum()/ctx.mask.sum()<0.9), 'signature':ctx.signature}
    write_json(ctx.out/f'epoch_{epoch}.json',report)
    print('COMPOSITE',json.dumps(report),flush=True)


def features(bands):
    """Four reflectance bands + NDVI + GNDVI + visible brightness; all finite or NaN."""
    b,g,r,n=np.asarray(bands,dtype='float32')
    def ratio(x,y):
        den=x+y
        out=np.full_like(den,np.nan)
        np.divide(x-y,den,out=out,where=np.isfinite(den)&(den>1e-6))
        return out
    return np.stack([b,g,r,n,ratio(n,r),ratio(n,g),(b+g+r)/3])


def parcel_stat(valid_pixels,total_pixels,area_m2,delta_values):
    coverage=valid_pixels/total_pixels if total_pixels else 0.0
    sufficient=(valid_pixels>=MIN_PARCEL_PIXELS and coverage>=MIN_PARCEL_COVERAGE and area_m2>=900)
    if not sufficient:
        return {'valid_pixels':int(valid_pixels),'coverage_fraction':float(coverage),
                'changed_fraction':None,'mean_ndvi_change':None,'flag':'insufficient_data',
                'interpretation':'Fewer than 9 valid joint 10m pixel centres, area <900m², or <70% joint coverage; no change conclusion.'}
    changed=float(np.mean(np.abs(delta_values)>=NDVI_THRESHOLD))
    return {'valid_pixels':int(valid_pixels),'coverage_fraction':float(coverage),'changed_fraction':changed,
            'mean_ndvi_change':float(np.mean(delta_values)),
            'flag':'eo_change_candidate' if changed>=0.25 else 'no_threshold_exceedance',
            'interpretation':DISCLAIMER+' No-threshold-exceedance does not prove no change.'}


def signals(ctx):
    with np.load(ctx.out/'composite_2020.npz',allow_pickle=False) as z:d0=z['ndvi']
    with np.load(ctx.out/'composite_2025.npz',allow_pickle=False) as z:d1=z['ndvi']
    delta=d1-d0
    joint=np.isfinite(delta)&ctx.mask
    delta[~joint]=np.nan
    tif(ctx,'ndvi_change.tif',delta,['NDVI_2025_minus_2020'])
    candidates=np.full(joint.shape,255,dtype='uint8')
    candidates[joint]=0
    candidates[joint&(delta<=-NDVI_THRESHOLD)]=1
    candidates[joint&(delta>=NDVI_THRESHOLD)]=2
    tif(ctx,'ndvi_change_candidates.tif',candidates,['0 below threshold, 1 decrease, 2 increase, 255 nodata'],nodata=255)
    np.savez_compressed(ctx.out/'change.npz',delta=delta,valid=joint,candidates=candidates)
    tx=Transformer.from_crs('EPSG:4326',ctx.crs,always_xy=True)
    by_uid={}
    for f in read_json(ctx.data/'parcels.geojson')['features']:
        uid=f['properties']['uid']
        try:
            geom=geometry_transform(tx.transform,shape(f['geometry']))
            if geom.is_empty or not geom.is_valid:
                raise ValueError('Invalid geometry; not silently repaired')
            box=window_from_bounds(*geom.bounds,ctx.transform)
            c0=max(0,math.floor(box.col_off));r0=max(0,math.floor(box.row_off))
            c1=min(ctx.width,math.ceil(box.col_off+box.width));r1=min(ctx.height,math.ceil(box.row_off+box.height))
            if c1<=c0 or r1<=r0:
                by_uid[uid]=parcel_stat(0,0,geom.area,np.array([]));continue
            pm=geometry_mask([mapping(geom)],(r1-r0,c1-c0),
                             rasterio.windows.transform(Window(c0,r0,c1-c0,r1-r0),ctx.transform),invert=True,all_touched=False)
            pv=pm&joint[r0:r1,c0:c1]
            vals=delta[r0:r1,c0:c1][pv]
            by_uid[uid]=parcel_stat(int(pv.sum()),int(pm.sum()),geom.area,vals)
        except (ValueError,TypeError) as exc:
            by_uid[uid]=parcel_stat(0,0,0,np.array([]))
            by_uid[uid]['interpretation']='Insufficient data: '+safe_error(exc)
    result={'by_uid':by_uid,'notes':[DISCLAIMER,
       'Independent per-representation pixel-centre masks retain overlapping source geometries; these are not unique legal parcels.',
       'Threshold |NDVI2025-NDVI2020| >=0.20; parcel candidate if >=25% of valid pixels exceed it. Analytic defaults, not legal tolerances.',
       'At least 2 clear observations per epoch, 9 joint pixels, 900m² geometry area and 70% joint coverage required.',
       'Small parcels and mixed pixels are not made reliable merely by passing these screening thresholds.']}
    write_json(ctx.out/'parcel_signals.json',result)
    report={'interpretation':DISCLAIMER,'joint_valid_pixels':int(joint.sum()),
            'joint_coverage_fraction':float(joint.sum()/ctx.mask.sum()),'ndvi_absolute_threshold':NDVI_THRESHOLD,
            'changed_pixel_fraction':float((np.abs(delta[joint])>=NDVI_THRESHOLD).mean()) if joint.any() else None,
            'mean_ndvi_change':float(delta[joint].mean()) if joint.any() else None,
            'parcel_signal_counts':dict(Counter(v['flag'] for v in by_uid.values())),
            'parcel_representation_count':len(by_uid)}
    write_json(ctx.out/'change_metrics.json',report)
    print('SIGNALS',json.dumps(report),flush=True)


def geographic_rgba(ctx,rgba,filename):
    bounds=transform_bounds(ctx.crs,'EPSG:4326',*ctx.bounds,densify_pts=21)
    dst=np.zeros_like(rgba)
    geo=from_bounds(*bounds,ctx.width,ctx.height)
    # nearest RGBA avoids interpolation of valid colours with transparent no-data borders.
    for i in range(4):
        reproject(rgba[i],dst[i],src_transform=ctx.transform,src_crs=ctx.crs,
                  dst_transform=geo,dst_crs='EPSG:4326',resampling=Resampling.nearest,num_threads=1)
    Image.fromarray(np.moveaxis(dst,0,-1),'RGBA').save(ctx.out/filename)
    return list(bounds)


def overlays(ctx):
    layers=[]
    def add(layer_id,title,rgba,kind,date_range,legend):
        fn=layer_id+'.png'
        bounds=geographic_rgba(ctx,rgba,fn)
        layers.append({'id':layer_id,'title':title,'image':fn,'bounds_wgs84':bounds,
                       'kind':kind,'date_range':date_range,'legend':legend,'status':'completed'})
    for epoch in EPOCHS:
        path=ctx.out/f'composite_{epoch}.npz'
        if not path.exists():continue
        with np.load(path,allow_pickle=False) as z:
            b=z['reflectance'];nd=z['ndvi'];count=z['count']
        ep=read_json(ctx.out/f'epoch_{epoch}.json')
        dates=sorted(ep['actual_dates']);date_range=[dates[0],dates[-1]]
        valid=np.all(np.isfinite(b),axis=0)
        rgb=np.clip(np.nan_to_num(b[[2,1,0]])/0.3,0,1)**(1/2.2)
        rgba=np.concatenate([(rgb*255).astype('uint8'),(valid*255).astype('uint8')[None]])
        add('rgb_'+epoch,f'{epoch} Sentinel-2 clear median RGB',rgba,'rgb',date_range,
            [{'color':'#ffffff','label':'Fixed reflectance stretch 0–0.30; gamma 2.2; transparent = insufficient clear data'}])
        frac=np.clip(np.nan_to_num(nd),0,1)
        rgb=np.stack([225*(1-frac)+25*frac,210*(1-frac)+125*frac,155*(1-frac)+65*frac])
        rgba=np.concatenate([rgb.astype('uint8'),(np.isfinite(nd)*255).astype('uint8')[None]])
        add('ndvi_'+epoch,f'{epoch} NDVI',rgba,'ndvi',date_range,
            [{'color':'#e1d29b','label':'NDVI ≤0'},{'color':'#197d41','label':'NDVI 1; transparent = insufficient data'}])
        rgb=np.stack([220-count*50,230-count*35,240-count*10]).clip(0,255).astype('uint8')
        rgba=np.concatenate([rgb,(ctx.mask*210).astype('uint8')[None]])
        add('coverage_'+epoch,f'{epoch} clear observation count',rgba,'coverage',date_range,
            [{'color':'#dce6f0','label':'0 clear dates'},{'color':'#467dd2','label':f'{ep["scene_count"]} clear dates; analysis requires ≥2'}])
    if (ctx.out/'change.npz').exists():
        with np.load(ctx.out/'change.npz',allow_pickle=False) as z:c=z['candidates'];valid=z['valid']
        rgba=np.zeros((4,ctx.height,ctx.width),dtype='uint8')
        for cls,color in {0:(210,220,225,110),1:(178,70,69,225),2:(30,137,91,225)}.items():
            for ch,val in enumerate(color):rgba[ch,c==cls]=val
        add('ndvi_change','Exploratory NDVI-change candidates',rgba,'change',['2020-01-01','2025-03-31'],
            [{'color':'#b24645','label':'NDVI decrease ≤−0.20'},{'color':'#1e895b','label':'Increase ≥+0.20'},
             {'color':'#d2dce1','label':'Below threshold; not proof of no change'}])
    # Preserve RF layers if overlays are regenerated after fitting.
    existing=read_json(ctx.out/'layers.json')['layers']
    layers.extend([l for l in existing if l['id'].startswith('rf_') or l['id']=='worldcover_2020'])
    write_json(ctx.out/'layers.json',{'layers':layers,'notes':[DISCLAIMER,
        'All PNGs genuinely reprojected to EPSG:4326; bounds are their geographic grid edges. Analytical GeoTIFFs remain on the manifest 10m projected grid.',
        'Same requested Jan–Mar windows, but cloud-selected actual dates differ. Phenology, residual cloud, sensor and processing differences can mimic change.']})


def update_status(ctx,error=None):
    prior=read_json(ctx.out/'status.json')
    epochs=[read_json(ctx.out/f'epoch_{e}.json') for e in EPOCHS if (ctx.out/f'epoch_{e}.json').exists()]
    metrics={}
    for key,fn in [('change','change_metrics.json'),('rf','model_metrics.json')]:
        if (ctx.out/fn).exists():metrics[key]=read_json(ctx.out/fn)
    complete=len(epochs)==2 and bool(metrics.get('change')) and metrics.get('rf',{}).get('state')=='completed'
    notes=[DISCLAIMER,'2020 versus 2025 is an exploratory comparison, not a legal validity period.',
           'WorldCover agreement is proxy agreement, not independent GNSS/cadastral accuracy or 2025 ground truth.',
           'No RTK code, local undated RGB raster, or legal boundary type was used as a training/check label.']
    if any(e.get('expansion_needed') for e in epochs):notes.append('AOI coverage <90% at >=2 clear observations; consider bounded additional scenes. Small/poor parcels remain insufficient_data.')
    old_errors=list(dict.fromkeys(prior.get('execution_errors',[])+[w for w in prior.get('warnings',[]) if w.startswith('Execution error')]))
    if error:old_errors.append('Execution error: '+error)
    if complete and not error and old_errors:
        notes.append('Earlier execution/setup errors were resolved by a successful rerun; exact messages retained in execution_errors.')
    files=sorted(p.name for p in ctx.out.iterdir() if p.is_file() and p.suffix in {'.json','.tif','.png','.xml','.joblib'} and p.name!='status.json')
    state='completed' if complete and not error else ('partial' if epochs or (ctx.out/'selection.json').exists() else 'blocked')
    summary=('Actual Sentinel composites, geographic overlays, parcel screening and spatial-holdout proxy RF completed.' if state=='completed'
             else 'EO execution is partial; see actual stage outputs, warnings and metrics. Uncomputed metrics are not claimed.')
    write_json(ctx.out/'status.json',{'state':state,'summary':summary,'epochs':epochs,
               'warnings':notes+(old_errors if state!='completed' else []), 'execution_errors':old_errors,
               'files':files,'metrics':metrics,'retrieved_at':now(),'case_study':ctx.manifest['case_study'],
               'grid':ctx.grid,'stage_states':{'composites':'completed' if len(epochs)==2 else 'pending',
               'parcel_signals':'completed' if metrics.get('change') else 'pending',
               'trained_rf':metrics.get('rf',{}).get('state','pending')}})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parents[1]/'data')
    parser.add_argument('--stage',choices=['catalogue','acquire','composite','signals','overlays','model','status','all'],default='all')
    parser.add_argument('--epoch',choices=list(EPOCHS))
    parser.add_argument('--scene-index',type=int)
    parser.add_argument('--scenes',type=int,default=3)
    parser.add_argument('--expansion-reason',help='Required to select >3 scenes; record observed coverage issue')
    args=parser.parse_args()
    ctx=Context(args.data_dir)
    stages=['catalogue','acquire','composite','signals','overlays','model'] if args.stage=='all' else [args.stage]
    try:
        for stage in stages:
            if stage=='catalogue':
                if args.stage=='all' and (ctx.out/'selection.json').exists():pass
                else:catalogue(ctx,args.scenes,args.expansion_reason)
            elif stage=='acquire':
                sel=read_json(ctx.out/'selection.json')
                for epoch in ([args.epoch] if args.epoch else EPOCHS):
                    ids=[args.scene_index] if args.scene_index is not None else range(len(sel['epochs'][epoch]['selected']))
                    for i in ids:acquire(ctx,epoch,i);update_status(ctx)
            elif stage=='composite':
                for epoch in ([args.epoch] if args.epoch else EPOCHS):composite(ctx,epoch)
            elif stage=='signals':signals(ctx)
            elif stage=='overlays':overlays(ctx)
            elif stage=='model':
                # Explicit trusted source directory, so -I processing never imports from input data.
                sys.path.insert(0,str(Path(__file__).resolve().parent))
                import model_rf
                model_rf.run(ctx)
            update_status(ctx)
    except Exception as exc:
        err=type(exc).__name__+': '+safe_error(exc)
        update_status(ctx,err)
        print(err,file=sys.stderr,flush=True)
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
