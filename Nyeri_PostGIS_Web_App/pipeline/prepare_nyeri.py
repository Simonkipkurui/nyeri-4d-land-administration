"""Build a traceable, read-only-derived Nyeri application dataset.
Run in an environment with openpyxl, pyshp, shapely and pyproj installed.
This exports candidate representations, never an authoritative cadastral register.
"""
from pathlib import Path
import argparse, hashlib, json, re
from datetime import datetime, timezone
from collections import Counter, defaultdict
import shapefile
from shapely.geometry import shape, mapping, Point, box
from shapely.ops import transform, unary_union
from pyproj import CRS, Transformer
from openpyxl import load_workbook


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda:f.read(1024*1024),b''):h.update(part)
    return h.hexdigest()


def build(source_root,output_data):
    root=Path(source_root).resolve(); out=Path(output_data).resolve();out.mkdir(parents=True,exist_ok=True)
    if out==root or root in out.parents and 'Nyeri_Prepared_Parcels_and_Review' in out.parts:raise ValueError('Output must not replace an input dataset')
    src=root/'Methodology_Stage2/Nyeri_Objective2_Review.xlsx'
    w=load_workbook(src,data_only=True,read_only=True)
    obs=list(w['Observations'].iter_rows(min_row=5,values_only=True)); expected={r[0]:r for r in w['Parcels'].iter_rows(min_row=5,values_only=True)}
    if len(obs)!=598 or len(expected)!=3088:raise ValueError('Nyeri source snapshot changed; review the source selection before regenerating')
    provenance=[{'relative_path':str(src.relative_to(root)).replace('\\','/'),'sha256':digest(src),'purpose':'Source review snapshot and active UID selection'}]
    old=root/'Nyeri_Prepared_Parcels_and_Review'; new=root/'Nyeri_Sheet5'
    loaded={}; original_review={}; ref=[]; sheet5=set()
    for p in [old/'Nyeri_Parcels.shp',old/'Nyeri_Review.shp',old/'Nyeri_Reference.shp',new/'Nyeri_Sheet5.shp']:
        if CRS.from_wkt(p.with_suffix('.prj').read_text()).to_epsg()!=32737:raise ValueError(f'Unexpected CRS in {p.name}')
        for ext in ['.shp','.shx','.dbf','.prj','.cpg']:
            side=p.with_suffix(ext);provenance.append({'relative_path':str(side.relative_to(root)).replace('\\','/'),'sha256':digest(side),'purpose':'Source geometry/attributes/CRS'})
        r=shapefile.Reader(str(p),encoding='utf-8'); fields=[f[0] for f in r.fields[1:]]
        for sr in r.iterShapeRecords():
            attrs=dict(zip(fields,sr.record));g=shape(sr.shape.__geo_interface__);uid=attrs['UID']
            if not g.is_valid or g.is_empty:raise ValueError(f'Invalid source geometry {uid}; no automatic repair applied')
            if p.stem=='Nyeri_Reference':ref.append((attrs,g,'Source reference representation; excluded from active candidates'))
            else:
                if p.stem=='Nyeri_Review':original_review[uid]=(attrs,g)
                if p.stem=='Nyeri_Sheet5':sheet5.add(uid)
                if uid in expected:loaded[uid]=(attrs,g)
    assert len(sheet5)==849 and set(loaded)==set(expected)
    for uid,(a,g) in original_review.items():
        if uid not in expected:ref.append((a,g,'Superseded 806-record Sheet5 source alternative; not a legal historical state'))
    assert len(ref)==891
    cols=[('PARCEL_ID',1),('REG_AREA',2),('MAP_SHEET',3),('BOUND_TYPE',4),('ID_STAT',5),('REC_STAT',6),('SOURCE',7),('RIM_FILE',8),('FLAGS',9)]
    norm=lambda v:'' if v is None else str(v).strip()
    for uid,(a,g) in loaded.items():
        for k,j in cols:
            if norm(a[k])!=norm(expected[uid][j]):raise ValueError(f'Attribute mismatch {uid}: {k}')
    now=datetime.now(timezone.utc).isoformat();tx=Transformer.from_crs(32737,4326,always_xy=True)
    def feature(a,g,reference_reason=None):
        p={'uid':a['UID'],'parcel_id':a.get('PARCEL_ID') or None,'registration_area':a.get('REG_AREA'),'map_sheet':a.get('MAP_SHEET'),'boundary_note':a.get('BOUND_TYPE'),'boundary_type':'unconfirmed','record_status':a.get('REC_STAT'),'id_status':a.get('ID_STAT'),'source':a.get('SOURCE'),'source_fid':a.get('SRC_FID'),'original_id':a.get('ORIG_ID'),'original_name':a.get('ORIG_NAME'),'parent_id':a.get('PARENT_ID') or None,'area_m2':float(g.area),'perimeter_m':float(g.length),'geom_status':a.get('GEOM_STAT'),'flags':[x for x in re.split('[;|]',a.get('FLAGS') or '') if x],'valid_from':None,'valid_to':None,'processing_date':a.get('QC_DATE'),'dataset_version':'user_selected_sheet5' if a['UID'] in sheet5 else 'retained_source_candidate','source_attributes':a}
        if reference_reason:p.update(reference_reason=reference_reason,record_status='SOURCE_REFERENCE',dataset_version='archived_source_representation')
        return {'type':'Feature','id':a['UID'],'properties':p,'geometry':mapping(transform(tx.transform,g))}
    active=[feature(*loaded[u]) for u in expected];refs=[feature(a,g,why) for a,g,why in ref]
    assert len({x['id'] for x in refs})==891 and not(set(x['id'] for x in refs)&set(expected))
    hypotheses={'wc':'Possible wall corner (unconfirmed)','fc':'Possible fence corner (unconfirmed)','BM1':'Possible benchmark/control label (unconfirmed)','fc float':'Possible fence corner; float qualifier requires receiver-quality evidence','wc fl':'Possible wall corner; fl qualifier unresolved'}
    points=[]
    for r in obs:
        p={'uid':r[0],'source_file':r[1],'source_row':r[2],'point_id':str(r[3]),'easting_m':r[5],'northing_m':r[4],'elevation_original':r[6],'code_original':r[7],'code':r[8],'role':r[10],'provisional_meaning':hypotheses.get(r[8]),'interpretation_status':'unconfirmed_hypothesis','match_confirmed':r[13]=='Yes','rtk_quality_confirmed':r[14]=='Yes','reference_geometry_confirmed':r[15]=='Yes','nearest_parcel_uid':r[18],'boundary_screen_m':r[20],'nearest_record_status':r[21]}
        points.append({'type':'Feature','id':r[0],'properties':p,'geometry':mapping(Point(*tx.transform(r[5],r[4])))})
    assert all(p['properties']['role']=='Unclassified' and not p['properties']['match_confirmed'] for p in points)
    groups=defaultdict(list)
    for f in active:groups[(f['properties']['registration_area'],f['properties']['map_sheet'])].append(f)
    gaz=[]
    for (area,sheet),features in sorted(groups.items()):
        geoms=[shape(f['geometry']) for f in features];bounds=unary_union(geoms).bounds;centre=box(*bounds).centroid
        gaz.append({'id':'GAZ_'+hashlib.sha256(f'{area}|{sheet}'.encode()).hexdigest()[:12],'name':f'{area} / {sheet}','entity_type':'cadastral_source_unit','aliases':[],'registration_area':area,'map_sheet':sheet,'bbox_wgs84':list(bounds),'centroid_wgs84':[centre.x,centre.y],'parcel_uids':[f['id'] for f in features],'source_refs':sorted(set(f['properties']['source'] for f in features)),'status':'source_derived_not_authoritative','valid_from':None,'valid_to':None})
    geom_union=unary_union([g for a,g in loaded.values()]);bounds_utm=geom_union.bounds;bounds_geo=transform(tx.transform,geom_union).bounds
    aoi=box(*bounds_utm).buffer(250).envelope; aoi_geo=transform(tx.transform,aoi)
    events=[]
    for f in active:
        is_s5=f['id'] in sheet5
        events.append({'event_id':'INGEST_'+f['id'],'uid':f['id'],'event_type':'selected_source_ingested' if is_s5 else 'retained_source_ingested','recorded_at':now,'valid_from':None,'valid_to':None,'description':'User-selected Sheet5 source copied into research dataset; parcel ID remains unresolved' if is_s5 else 'Existing source candidate copied without geometry adjustment','evidence_ref':'Nyeri_Sheet5/Sheet5_Update_Notes.txt' if is_s5 else f['properties']['source'],'not_legal_event':True})
    for f in refs:events.append({'event_id':'REFERENCE_'+f['id'],'uid':f['id'],'event_type':'source_reference_preserved','recorded_at':now,'valid_from':None,'valid_to':None,'description':f['properties']['reference_reason'],'evidence_ref':'Nyeri_Sheet5/Sheet5_Update_Notes.txt' if f['properties']['source'].startswith('5/') else 'Nyeri_Prepared_Parcels_and_Review/Import_and_Limitations.txt','not_legal_event':True})
    ds=sorted(float(r[20]) for r in obs)
    def percentile(p):
        at=(len(ds)-1)*p;lo=int(at);hi=min(lo+1,len(ds)-1);return ds[lo]+(ds[hi]-ds[lo])*(at-lo)
    screening={'n':len(ds),'within_5m':sum(x<=5 for x in ds),'within_5_fraction':sum(x<=5 for x in ds)/len(ds),'median_m':percentile(.5),'mean_m':sum(ds)/len(ds),'p90_m':percentile(.9),'p95_m':percentile(.95),'max_m':max(ds)}
    limitations=['Research candidate representations, not authoritative legal parcels.','All legal boundary types unconfirmed; FIXED_MAP is a source-map note only.','All RTK feature roles remain unclassified. Code interpretations are hypotheses, not ground truth.','Distances to nearby mapped boundaries are proximity screening, not positional errors or RMSE.','Sheet5 IDs remain unresolved; no arbitrary identifiers were inferred.','Source/version ingestion timestamps are not dates of legal boundary change.','EO changes at Sentinel resolution cannot redefine cadastral boundaries.','Gazetteer entries are source-derived cadastral units, not an authoritative place-name register.','Local undated RGB raster is not automatically registered or an NIR source.']
    manifest={'schema_version':'1.0','case_study':'Nyeri','generated_at':now,'analysis_crs':'EPSG:32737','map_crs':'EPSG:4326','bbox_wgs84':list(bounds_geo),'bbox_utm':list(bounds_utm),'analysis_aoi_bbox_wgs84':list(aoi_geo.bounds),'analysis_aoi_note':'Envelope of selected candidate geometries plus 250m working margin; not an administrative boundary.','counts':{'active_parcels':len(active),'prepared':sum(f['properties']['record_status']=='PREPARED' for f in active),'review':sum(f['properties']['record_status']=='REVIEW' for f in active),'observations':len(points),'references':len(refs),'gazetteer_entities':len(gaz)},'screening':screening,'limitations':limitations,'provenance':provenance,'code_counts':dict(Counter(r[8] for r in obs))}
    def stage(id,objective,title,state,description,next_action,evidence):return {'id':id,'objective':objective,'title':title,'state':state,'description':description,'next_action':next_action,'evidence_needed':evidence,'limitations':[]}
    stages=[stage('source','2','Cadastral source preparation','implemented','Verified active source selection; source provenance retained.','Maintain sheet/version distinctions and review unresolved IDs.',['RIM/survey reference evidence']),stage('boundary_type','2','Boundary type classification','partial','Map-note evidence retained; legal types unconfirmed.','Review fixed/general status with appropriate source evidence.',['Survey/registry evidence']),stage('rtk','2','GNSS reference preparation','partial','Observations preserved, roles and matches unconfirmed.','Confirm feature roles and independent reference matches.',['Field dictionary','RTK quality records','Matched reference features']),stage('eo','2','EO preprocessing and change candidates','pending','Planetary Computer pipeline will report actual run status separately.','Inspect dated imagery availability, clouds and comparable seasonal coverage.',['Dated imagery','Source metadata']),stage('model','2','RF / 4D model assessment','pending','No cadastral ground-truth labels established.','Use explicitly qualified proxy labels only for demonstrations, or obtain independent labels.',['Independent reference labels','Spatial holdout']),stage('boundary_review','2','Boundary verification routes','partial','Software can route evidence requests; no authority decisions automated.','Use general/fixed review routes only when type evidence supports them.',['Registrar/survey professional review']),stage('accuracy','2','Positional accuracy validation','blocked','No independently confirmed check-point correspondence.','Confirm correspondence, datum and reference quality before residual statistics.',['Independent check points']),stage('database','2','Spatiotemporal database','pending','Schema/runtime implementation status supplied by local system.','Keep valid time separate from recording time.',['Approved validity evidence']),stage('gazetteer','3','Geographic gazetteer','partial','Seed entries derived from actual cadastral source units.','Review names and integrate historical/name evidence without inventing aliases.',['Authoritative name/historical sources']),stage('platform','3','Web mapping and review tracking','pending','Local UI/API implementation status supplied by system.','Test map, search, access control and review audit trail.',['Local user setup']),stage('integrations','3','External services','blocked','No eCitizen/GeoNames/government connection is configured.','Configure real authorised services when access is available.',['Credentials/authorisation','Server configuration']),stage('institutional','1','Institutional and policy research','not_assessed','Outside this continuation; no questionnaire results invented.','Integrate documented research findings into system requirements.',['Policy/interview/questionnaire sources'])]
    fc=lambda features:{'type':'FeatureCollection','features':features}
    outputs={'manifest.json':manifest,'parcels.geojson':fc(active),'observations.geojson':fc(points),'references.geojson':fc(refs),'gazetteer.json':{'entities':gaz,'notes':['Source-derived cadastral units; aliases/validity dates not invented.']},'lineage.json':{'events':events,'notes':['Events describe processing/source selection, not legal or physical cadastral change.']},'methodology.json':{'stages':stages,'notes':['Software implementation and scientific validation are separate states.']},'analysis_aoi.geojson':fc([{'type':'Feature','properties':{'purpose':manifest['analysis_aoi_note']},'geometry':mapping(aoi_geo)}])}
    for name,obj in outputs.items():(out/name).write_text(json.dumps(obj,ensure_ascii=False,separators=(',',':'),allow_nan=False),encoding='utf-8')
    (out/'data_checks.json').write_text(json.dumps({'state':'passed','source_attributes_match_workbook':True,'all_geometry_valid':True,'duplicates_excluded':True,'counts':manifest['counts'],'outputs_sha256':{name:digest(out/name) for name in outputs}},indent=2))
    print(json.dumps({'counts':manifest['counts'],'bbox_wgs84':manifest['bbox_wgs84'],'analysis_aoi_bbox_wgs84':manifest['analysis_aoi_bbox_wgs84'],'screening':screening},indent=2))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--source-root',required=True);parser.add_argument('--output-data',required=True);args=parser.parse_args();build(args.source_root,args.output_data)
