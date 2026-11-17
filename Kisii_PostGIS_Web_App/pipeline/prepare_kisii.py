"""Build a separate, provenance-preserving Kisii research dataset. No source geometry edits."""
from pathlib import Path
from collections import Counter,defaultdict
from datetime import datetime,timezone
import argparse,csv,hashlib,json,math,re,shutil,sqlite3,struct
import numpy as np
import shapefile
from shapely.geometry import shape,mapping,Point,Polygon,box
from shapely import force_3d,to_wkb,from_wkb
from shapely.ops import transform,unary_union
from shapely.strtree import STRtree
from pyproj import CRS,Transformer
from pyproj.transformer import TransformerGroup,AreaOfInterest


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def write_json(path,value):Path(path).write_text(json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')
def fc(features):return {'type':'FeatureCollection','features':features}
def feature(uid,properties,geometry):return {'type':'Feature','id':uid,'properties':properties,'geometry':mapping(geometry)}
def write_csv(path,rows,fields=None):
    with Path(path).open('w',encoding='utf-8-sig',newline='') as handle:
        writer=csv.DictWriter(handle,fieldnames=fields or list(rows[0]));writer.writeheader();writer.writerows(rows)


def read_sources(root):
    sources=sorted((root/'kisii shapefile 1').rglob('*.shp'),key=lambda p:int(re.search(r'\d+',p.parent.name).group()))
    if len(sources)!=8:raise ValueError('Expected eight reviewed source sheets; do not silently select a changed source set')
    parcels=[];provenance=[];counts={}
    for path in sources:
        if CRS.from_wkt(path.with_suffix('.prj').read_text()).to_epsg()!=21036:raise ValueError('Unexpected source CRS')
        reader=shapefile.Reader(str(path));sheet=path.parent.name;counts[sheet]=len(reader)
        for companion in sorted(path.parent.glob(path.stem+'.*')):
            if companion.is_file():provenance.append({'relative_path':companion.relative_to(root).as_posix(),'sha256':digest(companion),'purpose':'Original source geometry/attributes/CRS/sidecar; no modification'})
        for i,record in enumerate(reader.iterShapeRecords()):
            g=shape(record.shape.__geo_interface__)
            if g.is_empty or not g.is_valid:raise ValueError('A source geometry requires review; automatic boundary repair is disabled')
            if any(z!=0 for z in record.shape.z):raise ValueError('Nonzero source Z discovered; review vertical evidence before this zero-Z preservation path')
            attrs=record.record.as_dict();candidate=attrs.get('Parcel_ID')
            if candidate in {None,0,0.0,''}:candidate=None
            elif isinstance(candidate,(int,float)) and float(candidate).is_integer():candidate=str(int(candidate))
            else:candidate=str(candidate)
            uid='KS_RIM'+re.search(r'\d+',sheet).group().zfill(2)+'_'+str(i+1).zfill(6)
            parcels.append({'uid':uid,'sheet':sheet,'source':path.relative_to(root).as_posix(),'fid':i,
                'attributes':attrs,'candidate_id':candidate,'native_geometry':g,'source_geometry_z':force_3d(g,z=0),'flags':[]})
    if len(parcels)!=1460:raise ValueError('Reviewed source count changed')
    return parcels,provenance,counts


def gpkg(path,layers):
    with sqlite3.connect(path) as c:
        c.execute('PRAGMA application_id=1196437808');c.execute('PRAGMA user_version=10300')
        c.executescript('''CREATE TABLE gpkg_spatial_ref_sys(srs_name TEXT NOT NULL,srs_id INTEGER PRIMARY KEY,organization TEXT NOT NULL,organization_coordsys_id INTEGER NOT NULL,definition TEXT NOT NULL,description TEXT);
        CREATE TABLE gpkg_contents(table_name TEXT PRIMARY KEY,data_type TEXT NOT NULL,identifier TEXT UNIQUE,description TEXT DEFAULT '',last_change DATETIME NOT NULL,min_x DOUBLE,min_y DOUBLE,max_x DOUBLE,max_y DOUBLE,srs_id INTEGER);
        CREATE TABLE gpkg_geometry_columns(table_name TEXT NOT NULL,column_name TEXT NOT NULL,geometry_type_name TEXT NOT NULL,srs_id INTEGER NOT NULL,z TINYINT NOT NULL,m TINYINT NOT NULL,PRIMARY KEY(table_name,column_name));''')
        for sid,name in [(-1,'Undefined Cartesian'),(0,'Undefined geographic')]:c.execute('INSERT INTO gpkg_spatial_ref_sys VALUES(?,?,?,?,?,?)',(name,sid,'NONE',sid,'undefined',''))
        for sid in [4326,21036,32736]:c.execute('INSERT INTO gpkg_spatial_ref_sys VALUES(?,?,?,?,?,?)',(CRS.from_epsg(sid).name,sid,'EPSG',sid,CRS.from_epsg(sid).to_wkt('WKT1_GDAL'),'Stored CRS is not survey validation'))
        for name,srid,z,rows,description in layers:
            if not re.fullmatch('[a-z_]+',name):raise ValueError('Unsafe layer name')
            c.execute(f'CREATE TABLE {name}(fid INTEGER PRIMARY KEY,uid TEXT UNIQUE NOT NULL,properties TEXT NOT NULL,geom BLOB NOT NULL)')
            bounds=unary_union([g for uid,p,g in rows]).bounds if rows else (None,)*4
            c.execute('INSERT INTO gpkg_contents VALUES(?,?,?,?,?,?,?,?,?,?)',(name,'features',name,description,datetime.now(timezone.utc).isoformat().replace('+00:00','Z'),*bounds,srid))
            c.execute('INSERT INTO gpkg_geometry_columns VALUES(?,?,?,?,?,?)',(name,'geom','GEOMETRY',srid,z,0))
            for uid,p,g in rows:
                blob=b'GP\x00\x01'+struct.pack('<i',srid)+to_wkb(g,byte_order=1,output_dimension=3 if z else 2)
                c.execute(f'INSERT INTO {name}(uid,properties,geom) VALUES(?,?,?)',(uid,json.dumps(p,ensure_ascii=False,allow_nan=False),blob))
        if c.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('GeoPackage integrity failure')


def topology(parcels):
    geometries=[p['native_geometry'] for p in parcels];index=STRtree(geometries)
    overlaps=[];shared=[];numerical_floor=1e-6
    parent=list(range(len(parcels)))
    def root(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    for i,g in enumerate(geometries):
        for candidate in index.query(g):
            j=int(candidate)
            if j<=i:continue
            h=geometries[j];intersection=g.intersection(h)
            area=float(intersection.area)
            length=float(g.boundary.intersection(h.boundary).length)
            cross=parcels[i]['sheet']!=parcels[j]['sheet']
            if area>numerical_floor:
                overlaps.append({'uid_a':parcels[i]['uid'],'uid_b':parcels[j]['uid'],'sheet_a':parcels[i]['sheet'],'sheet_b':parcels[j]['sheet'],'area_m2':area,'cross_sheet':cross,'geometry':intersection})
                parcels[i]['flags'].append('BOUNDARY_OVERLAP');parcels[j]['flags'].append('BOUNDARY_OVERLAP')
            if length>0:
                shared.append({'uid_a':parcels[i]['uid'],'uid_b':parcels[j]['uid'],'shared_length_m':length,'cross_sheet':cross})
                parent[root(j)]=root(i)
    union=unary_union(geometries);voids=[]
    for part in ([union] if union.geom_type=='Polygon' else list(union.geoms)):
        if part.geom_type!='Polygon':continue
        for ring in part.interiors:
            g=Polygon(ring)
            if g.area>numerical_floor:voids.append(g)
    groups=defaultdict(list)
    for p in parcels:groups[p['sheet']].append(p['native_geometry'])
    units={name:unary_union(gs) for name,gs in groups.items()};joins=[]
    names=sorted(units)
    for i,a in enumerate(names):
        for b in names[i+1:]:
            ga,gb=units[a],units[b]
            joins.append({'source_unit_a':a,'source_unit_b':b,'minimum_distance_m':float(ga.distance(gb)),
                'intersection_area_m2':float(ga.intersection(gb).area),'shared_boundary_length_m':float(ga.boundary.intersection(gb.boundary).length)})
    summary={'measurement_crs':'EPSG:21036','individual_geometries_valid':len(parcels),'invalid_geometries':0,'overlap_pairs':len(overlaps),
             'within_sheet_overlap_pairs':sum(not p['cross_sheet'] for p in overlaps),'cross_sheet_overlap_pairs':sum(p['cross_sheet'] for p in overlaps),
             'overlap_pair_area_sum_m2':sum(p['area_m2'] for p in overlaps),'enclosed_void_candidates':len(voids),
             'enclosed_void_area_sum_m2':sum(g.area for g in voids),'exact_shared_boundary_pairs':len(shared),
             'cross_sheet_shared_boundary_pairs':sum(p['cross_sheet'] for p in shared),'shared_boundary_graph_components':len({root(i) for i in range(len(parcels))}),
             'geometry_repairs_applied':0,'numerical_area_floor_m2':numerical_floor,'discrepancy_tolerance_m':None,
             'note':'Area floor removes floating-point artefacts, not a cadastral discrepancy tolerance. Overlaps/voids require review; voids can be legitimate roads/open areas. No snapping, clipping, filling or parcel merging was applied.'}
    return summary,overlaps,voids,shared,joins


def export_shapefile(path,parcels):
    from shapely import orient_polygons
    writer=shapefile.Writer(str(path),shapeType=shapefile.POLYGON)
    for name,kind,width,decimal in [('UID','C',32,0),('SHEET','C',24,0),('SRC_FID','N',10,0),('CAND_ID','C',24,0),('ID_STATUS','C',20,0),('BOUND_TYPE','C',16,0),('FLAGS','C',200,0),('Shape_Leng','N',24,12),('Shape_Area','N',24,12),('Parcel_ID','N',18,0),('SOURCE','C',180,0)]:
        writer.field(name,kind,size=width,decimal=decimal)
    for p in parcels:
        g=orient_polygons(p['analysis_geometry'],exterior_cw=True)
        parts=[g] if g.geom_type=='Polygon' else list(g.geoms)
        rings=[]
        for part in parts:rings.extend([list(part.exterior.coords)]+[list(r.coords) for r in part.interiors])
        writer.poly(rings)
        writer.record(p['uid'],p['sheet'],p['fid'],p['candidate_id'] or '',p['properties']['id_status'],'general',';'.join(sorted(set(p['flags']))),p['attributes'].get('Shape_Leng'),p['attributes'].get('Shape_Area'),p['attributes'].get('Parcel_ID'),p['source'])
    writer.close();path.with_suffix('.prj').write_text(CRS.from_epsg(32736).to_wkt('WKT1_GDAL'));path.with_suffix('.cpg').write_text('UTF-8')


def build(root,app):
    data=app/'data';data.mkdir(parents=True,exist_ok=False)
    gis=app/'gis';gis.mkdir(exist_ok=True)
    parcels,provenance,sheet_counts=read_sources(root)
    summary,overlaps,voids,shared,joins=topology(parcels)
    group=TransformerGroup(21036,32736,always_xy=True,area_of_interest=AreaOfInterest(34.6,-0.8,34.9,-0.5),allow_ballpark=False)
    if not group.transformers:raise ValueError('No non-ballpark source datum transform available')
    tx=group.transformers[0];to_map=Transformer.from_crs(32736,4326,always_xy=True)
    transformation={'source_crs':'EPSG:21036','analysis_crs':'EPSG:32736','map_crs':'EPSG:4326','description':tx.description,
        'reported_operation_accuracy_m':tx.accuracy,'definition':tx.definition,'operations':[op.to_json_dict() for op in tx.operations],
        'note':'Operation accuracy is catalogue metadata, not measured survey error or a cadastral discrepancy tolerance. RTK WGS84/UTM36S remains an unconfirmed assumption.'}
    duplicate_ids=defaultdict(list)
    for p in parcels:
        if p['candidate_id']:duplicate_ids[(p['sheet'],p['candidate_id'])].append(p)
        else:p['flags'].append('UNRESOLVED_SOURCE_ID')
    for records in duplicate_ids.values():
        if len(records)>1:
            for p in records:p['flags'].append('REPEATED_SOURCE_ID')
    now=datetime.now(timezone.utc).isoformat();active=[];events=[];native_rows=[];analysis_rows=[]
    for p in parcels:
        g=transform(tx.transform,p['native_geometry']);p['analysis_geometry']=g
        attrs=p['attributes'];flags=sorted(set(p['flags']))
        properties={'uid':p['uid'],'parcel_id':p['candidate_id'],'legal_parcel_id':None,'registration_area':'KISII_CASE_STUDY',
            'map_sheet':p['sheet'],'source_sheet_label_status':'Derived from source folder, not independently authenticated RIM sheet identifier',
            'boundary_note':'GENERAL_USER_CONFIRMED','boundary_type':'general','boundary_type_evidence':'Explicit user confirmation recorded 2026-11-14',
            'legal_boundary_type_verified':False,'record_status':'REVIEW' if flags else 'PREPARED',
            'id_status':'SOURCE_ONLY' if p['candidate_id'] else 'UNRESOLVED','source':p['source'],'source_fid':str(p['fid']),
            'original_id':attrs.get('Parcel_ID'),'original_name':None,'parent_id':None,'area_m2':float(g.area),'perimeter_m':float(g.length),
            'native_area_m2':float(p['native_geometry'].area),'geom_status':'SOURCE_GEOMETRY_PRESERVED_TRANSFORMED_COPY','flags':flags,
            'valid_from':None,'valid_to':None,'processing_date':now[:10],'dataset_version':'original_source_sheet_snapshot',
            'source_crs':'EPSG:21036','transform_operation':'EPSG:1284','source_z_min':0.0,'source_z_max':0.0,
            'source_z_status':'All source Z values are zero, not qualified parcel heights','source_attributes':attrs}
        p['properties']=properties
        active.append(feature(p['uid'],properties,transform(to_map.transform,g)))
        native_rows.append((p['uid'],properties,p['source_geometry_z']));analysis_rows.append((p['uid'],properties,g))
        events.append({'event_id':'INGEST_'+p['uid'],'uid':p['uid'],'event_type':'source_sheet_snapshot_ingested','recorded_at':now,
            'valid_from':None,'valid_to':None,'description':'Original source geometry and attributes preserved; map/analysis copies transformed without topology adjustments',
            'evidence_ref':p['source'],'not_legal_event':True})
    raw_path=root/'objective2_outputs/data_processed/rtk_source_copy/KISII RAW DATA WGS 84.csv'
    provenance.append({'relative_path':raw_path.relative_to(root).as_posix(),'sha256':digest(raw_path),'purpose':'Preserved raw RTK source copy; matches earlier uploaded-source hash'})
    decisions=root/'objective2_outputs/logs/user_decisions.json'
    provenance.append({'relative_path':decisions.relative_to(root).as_posix(),'sha256':digest(decisions),'purpose':'User-confirmed general boundaries and intentionally unset thresholds'})
    boundaries=STRtree([p['analysis_geometry'].boundary for p in parcels]);points=[];source_points=[];distances=[]
    with raw_path.open(encoding='utf-8-sig',newline='') as handle:raw_rows=list(csv.reader(handle))
    if len(raw_rows)!=333 or any(len(r)!=5 for r in raw_rows):raise ValueError('RTK source format/count changed')
    for i,row in enumerate(raw_rows):
        north,east,height=map(float,row[1:4])
        if not all(math.isfinite(v) for v in [north,east,height]):raise ValueError('Nonfinite RTK coordinate')
        point=Point(east,north);nearest=int(boundaries.nearest(point));distance=float(point.distance(parcels[nearest]['analysis_geometry'].boundary));distances.append(distance)
        uid='KS_RTK_'+str(i+1).zfill(6)
        props={'uid':uid,'source_file':raw_path.name,'source_row':i+1,'point_id':row[0].strip(),'easting_m':east,'northing_m':north,
            'elevation_original':height,'code_original':row[4].strip(),'code':row[4].strip(),'role':'Unclassified',
            'provisional_meaning':'Possible corner label (unconfirmed hypothesis)','interpretation_status':'unconfirmed_hypothesis',
            'match_confirmed':False,'rtk_quality_confirmed':False,'reference_geometry_confirmed':False,
            'coordinate_reference_assumed':'EPSG:32736','coordinate_reference_confirmed':False,'observation_date':None,
            'vertical_datum':None,'height_type':None,'nearest_parcel_uid':parcels[nearest]['uid'],'boundary_screen_m':distance,
            'nearest_record_status':parcels[nearest]['properties']['record_status'],'original_csv_values':row,
            'screening_note':'Provisional-coordinate proximity only; no verified correspondence, residual, RMSE or threshold class.'}
        points.append(feature(uid,props,transform(to_map.transform,point)))
        source_points.append((uid,props,Point(east,north,height)))
    groups=defaultdict(list)
    for f in active:groups[f['properties']['map_sheet']].append(f)
    gaz=[]
    for sheet,features in groups.items():
        bounds=unary_union([shape(f['geometry']) for f in features]).bounds;centre=box(*bounds).centroid
        gaz.append({'id':'KS_GAZ_'+sheet,'name':'Kisii source unit / '+sheet,'entity_type':'cadastral_source_unit','aliases':[],
            'registration_area':'KISII_CASE_STUDY','map_sheet':sheet,'bbox_wgs84':list(bounds),'centroid_wgs84':[centre.x,centre.y],
            'parcel_uids':[f['id'] for f in features],'source_refs':sorted({f['properties']['source'] for f in features}),
            'status':'source_derived_not_authoritative','valid_from':None,'valid_to':None})
    union=unary_union([p['analysis_geometry'] for p in parcels]);map_union=transform(to_map.transform,union)
    aoi=box(*union.bounds).buffer(250).envelope;aoi_map=transform(to_map.transform,aoi)
    screening={'n':len(points),'within_5m':None,'within_5_fraction':None,'median_m':float(np.median(distances)),
        'mean_m':float(np.mean(distances)),'p90_m':float(np.quantile(distances,.9)),'p95_m':float(np.quantile(distances,.95)),
        'max_m':float(max(distances)),'threshold_policy':'No distance-based class/action threshold; tolerances intentionally unset'}
    limitations=['Research parcel representations, not independently certified legal parcels or a completed seamless municipal fabric.',
        'General boundaries are a user-confirmed working classification, not independently verified registry evidence.',
        'All authoritative parcel IDs remain unresolved; original candidate Parcel_ID values are retained without inventing missing numbers.',
        'RTK WGS84/UTM36S is provisional; field roles, date, correspondence and survey quality remain unconfirmed.',
        'EPSG:1284 operation accuracy is transformation metadata, not an observed error or survey tolerance.',
        'Proximity to mapped boundaries is screening, not residuals, RMSE or a pass rate. Discrepancy tolerances remain unset.',
        'Original source PolygonZ values are all zero and are not parcel heights. RTK vertical datum and height type are absent.',
        'Overlaps and enclosed voids require source review; roads/open areas can produce legitimate voids. No snapping, clipping or filling was performed.',
        'Processing dates are not observation or legal-change epochs; legal validity remains null.',
        'Source gazetteer units are not official place names or municipal boundaries.',
        'Sentinel-scale EO candidates cannot determine legal boundaries; WorldView/high-resolution boundary evidence is not available.']
    counts={'active_parcels':len(active),'prepared':sum(f['properties']['record_status']=='PREPARED' for f in active),
        'review':sum(f['properties']['record_status']=='REVIEW' for f in active),'observations':len(points),'references':0,'gazetteer_entities':len(gaz)}
    manifest={'schema_version':'1.0','case_study':'Kisii','generated_at':now,'analysis_crs':'EPSG:32736','source_crs':'EPSG:21036',
        'map_crs':'EPSG:4326','bbox_wgs84':list(map_union.bounds),'bbox_utm':list(union.bounds),'analysis_aoi_bbox_wgs84':list(aoi_map.bounds),
        'analysis_aoi_note':'Selected parcel envelope plus 250m working margin; not an authenticated municipality boundary.',
        'counts':counts,'screening':screening,'limitations':limitations,'provenance':provenance,'code_counts':dict(Counter(f['properties']['code'] for f in points)),
        'boundary_classification':{'working_type':'general','source':'User decision 2026-11-14','registry_verified':False},
        'discrepancy_tolerance_m':None,'coordinate_transformation':transformation}
    def stage(id,objective,title,state,description,next_action,evidence):
        return {'id':id,'objective':objective,'title':title,'state':state,'description':description,'next_action':next_action,'evidence_needed':evidence,'limitations':[]}
    stages=[stage('source','2','Source and sheet-join preparation','partial','Original attributes and valid individual geometries preserved; ambiguous overlaps/voids are not forced into a repaired fabric.','Review topology candidates against original RIM/field evidence.',['RIM join evidence','Authoritative IDs']),
        stage('boundary_type','2','Boundary working classification','partial','All general from explicit user confirmation; legal type not independently verified.','Retain classification provenance and obtain registry evidence.',['Registry/RIM evidence']),
        stage('rtk','2','RTK reference preparation','partial','333 raw observations preserved; coordinates/roles/matches remain provisional.','Confirm datum, date, controls, roles and independent correspondence.',['Receiver/export settings','Field dictionary','Control and quality records']),
        stage('eo','2','EO preprocessing and change screening','pending','Run only actual dated imagery; no substitute data or fabricated candidates.','Execute the Kisii-specific common-grid workflow.',['Dated imagery','Radiometric/cloud provenance']),
        stage('model','2','Land-cover RF proxy assessment','pending','No independent cadastral labels are supplied.','Use explicitly qualified proxy training and spatial holdout, then seek independent validation.',['Independent reference labels']),
        stage('boundary_review','2','General-boundary evidence review','partial','Software review routes are research-only, not authority decisions.','Review flagged source joins with appropriate evidence.',['Survey/registrar input']),
        stage('accuracy','2','Independent positional validation','blocked','No validated point-to-reference correspondence or confirmed RTK reference.','Complete the evidence-gated reference template; no RMSE before eligibility.',['Confirmed datum and independent references']),
        stage('database','2','Spatiotemporal and 4D evidence','partial','Separate snapshot prepared; 2D geometries and unqualified heights do not constitute validated 4D legal rights.','Keep recording time and unsupported legal dates separate.',['Legal temporal evidence','Vertical datum/height type']),
        stage('gazetteer','3','Source gazetteer','partial','Eight actual source units; no invented official names or aliases.','Validate names using authoritative/historical evidence.',['Name and historical sources']),
        stage('platform','3','Private PostGIS web platform','pending','Same tested core schema/UI as Nyeri, with separate Kisii data.','Test and deploy without changing Nyeri.',['PostGIS import','Private account and browser checks']),
        stage('integrations','3','External institutional services','blocked','No government, GeoNames or GeoServer connection is configured.','Use only authorised real integrations when available.',['Authorised service access']),
        stage('institutional','1','Institutional/policy research','not_assessed','No interview, questionnaire or policy results were invented.','Integrate independently documented findings.',['Institutional research evidence'])]
    outputs={'manifest.json':manifest,'parcels.geojson':fc(active),'observations.geojson':fc(points),'references.geojson':fc([]),
        'gazetteer.json':{'entities':gaz,'notes':['Source-derived units, not authoritative place names or administrative boundaries.']},
        'lineage.json':{'events':events,'notes':['Source/processing events are not asserted legal or physical parcel-change events.']},
        'methodology.json':{'stages':stages,'notes':['Software completion and independent scientific/administrative validation remain separate.']},
        'analysis_aoi.geojson':fc([feature('KS_ANALYSIS_AOI',{'purpose':manifest['analysis_aoi_note']},aoi_map)])}
    for name,value in outputs.items():write_json(data/name,value)
    write_json(gis/'CRS_TRANSFORMATIONS.json',transformation)
    write_json(gis/'TOPOLOGY_SUMMARY.json',summary)
    write_csv(gis/'overlap_pairs.csv',[{k:v for k,v in row.items() if k!='geometry'} for row in overlaps],['uid_a','uid_b','sheet_a','sheet_b','area_m2','cross_sheet'])
    write_csv(gis/'shared_boundary_pairs.csv',shared,['uid_a','uid_b','shared_length_m','cross_sheet'])
    write_csv(gis/'source_unit_join_metrics.csv',joins)
    write_csv(gis/'parcel_qa_register.csv',[{'uid':p['uid'],'source':p['source'],'source_fid':p['fid'],'map_sheet':p['sheet'],
        'candidate_id':p['candidate_id'],'legal_id':None,'id_status':p['properties']['id_status'],'status':p['properties']['record_status'],
        'flags':';'.join(sorted(set(p['flags']))),'geometry_adjusted':False} for p in parcels])
    copies=gis/'source_copies'
    for entry in provenance:
        path=root/entry['relative_path'];dest=copies/entry['relative_path'];dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,dest)
        if digest(dest)!=entry['sha256']:raise ValueError('Source copy integrity failure')
    overlap_rows=[('KS_OVERLAP_'+str(i+1),{k:v for k,v in row.items() if k!='geometry'},row['geometry']) for i,row in enumerate(overlaps)]
    void_rows=[('KS_VOID_'+str(i+1),{'area_m2':float(g.area),'status':'unexplained_candidate_not_automatically_error'},g) for i,g in enumerate(voids)]
    gpkg(gis/'Kisii_Research.gpkg',[
        ('source_parcels_z',21036,1,native_rows,'Original planar source geometry with retained zero Z; not measured heights.'),
        ('parcels_analysis',32736,0,analysis_rows,'Source-preserving transformed copies; no topology clipping/snapping.'),
        ('rtk_source_coordinates_z',32736,1,source_points,'Preserved raw coordinates/heights; horizontal reference provisional and vertical datum unknown.'),
        ('topology_overlap_candidates',21036,0,overlap_rows,'Native-CRS overlap candidates, not threshold-derived cadastral decisions.'),
        ('topology_void_candidates',21036,0,void_rows,'Enclosed voids may be legitimate roads/open space; not automatically filled.')])
    export_shapefile(gis/'Kisii_Parcels_Analysis',parcels)
    exported=shapefile.Reader(str(gis/'Kisii_Parcels_Analysis.shp'))
    if len(exported)!=len(parcels):raise ValueError('Consolidated shapefile count mismatch')
    for original,record in zip(parcels,exported.iterShapeRecords()):
        if not shape(record.shape.__geo_interface__).equals(original['analysis_geometry']):raise ValueError('Export changed a parcel footprint')
    source_unchanged=all(digest(root/e['relative_path'])==e['sha256'] for e in provenance)
    if not source_unchanged:raise ValueError('An original input changed')
    checks={'state':'passed','counts':counts,'original_sources_unchanged':True,'source_attribute_union_preserved_in_properties':True,
        'source_z_zero_values_preserved':True,'geometry_adjustments_applied':0,'individual_geometries_valid':True,'source_unit_counts':sheet_counts,
        'topology':summary,'outputs_sha256':{name:digest(data/name) for name in outputs},
        'limitations':['Valid individual geometries and preserved exports do not certify a continuous shared-boundary cadastral fabric.','GeoPackage properties retain full source attributes; shapefile metadata measurements are original values in the source CRS.']}
    write_json(data/'data_checks.json',checks)
    write_json(gis/'EXPORT_FIELD_MAPPING.json',{'original_fields':['Shape_Leng','Shape_Area','Parcel_ID'],'original_candidate_ids_retained_including_zero':True,
        'source_measurement_crs':'EPSG:21036','output_geometry_crs':'EPSG:32736','full_original_attributes':'GeoPackage properties/source_attributes and source_copies',
        'legal_ids_verified':False,'geometry_adjustments_applied':0})
    print(json.dumps({'counts':counts,'topology':summary,'rtk_screening':screening,'source_immutability_verified':True},indent=2))



if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--source-root',type=Path,required=True);parser.add_argument('--app-root',type=Path,required=True)
    args=parser.parse_args();build(args.source_root.resolve(),args.app_root.resolve())
