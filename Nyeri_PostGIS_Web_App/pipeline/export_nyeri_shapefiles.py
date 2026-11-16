"""Export the already selected Nyeri source records without re-running/altering EO inputs."""
from pathlib import Path
import argparse,json,shutil
import shapefile
from pyproj import CRS
p=argparse.ArgumentParser();p.add_argument('--source-root',required=True);p.add_argument('--data-dir',required=True);p.add_argument('--output-dir',required=True);a=p.parse_args()
root=Path(a.source_root);data=Path(a.data_dir);out=Path(a.output_dir);out.mkdir(parents=True,exist_ok=True)
expected={f['id']:f['properties'] for f in json.loads((data/'parcels.geojson').read_text())['features']}
refids={f['id'] for f in json.loads((data/'references.geojson').read_text())['features']}
old=root/'Nyeri_Prepared_Parcels_and_Review';latest=root/'Nyeri_Sheet5';active={};refs={};schema=None
for file in [old/'Nyeri_Parcels.shp',old/'Nyeri_Review.shp',old/'Nyeri_Reference.shp',latest/'Nyeri_Sheet5.shp']:
 r=shapefile.Reader(str(file),encoding='utf-8');fields=r.fields[1:];names=[f[0] for f in fields]
 if schema is None:schema=fields
 assert fields==schema and CRS.from_wkt(file.with_suffix('.prj').read_text()).to_epsg()==32737
 for sr in r.iterShapeRecords():
  attrs=dict(zip(names,sr.record));uid=attrs['UID']
  if uid in expected:active[uid]=(attrs,sr.shape)
  elif uid in refids:refs[uid]=(attrs,sr.shape)
assert set(active)==set(expected) and set(refs)==refids
outputs={}
for status,name in [('PREPARED','Nyeri_Prepared'),('REVIEW','Nyeri_Review'),('REFERENCE','Nyeri_Reference')]:
 rows=list(refs.values()) if status=='REFERENCE' else [active[u] for u in expected if expected[u]['record_status']==status]
 dest=out/name
 with shapefile.Writer(str(dest),shapeType=shapefile.POLYGON,encoding='utf-8') as w:
  for f in schema:w.field(*f)
  for attrs,geom in rows:
   attrs=dict(attrs)
   if status=='REFERENCE' and attrs.get('REC_STAT')=='REVIEW':attrs['REC_STAT']='SUPERSEDED'
   w.shape(geom);w.record(*[attrs.get(f[0]) for f in schema])
 shutil.copy2(old/'Nyeri_Parcels.prj',dest.with_suffix('.prj'));dest.with_suffix('.cpg').write_text('UTF-8')
 check=shapefile.Reader(str(dest),encoding='utf-8');assert len(check)==len(rows)
 for got,(source,geom) in zip(check.iterShapeRecords(),rows):
  assert list(got.shape.points)==list(geom.points) and list(got.shape.parts)==list(geom.parts)
  vals=dict(zip([f[0] for f in check.fields[1:]],got.record));want=dict(source)
  if status=='REFERENCE' and want.get('REC_STAT')=='REVIEW':want['REC_STAT']='SUPERSEDED'
  assert vals==want
 outputs[name]=len(rows)
(out/'Export_Validation.json').write_text(json.dumps({'counts':outputs,'all_output_geometry_coordinates_equal_selected_sources':True,'all_attributes_equal_except_explicit_superseded_reference_status':True,'crs':'EPSG:32737','does_not_certify_legal_parcels_or_gap_free_topology':True},indent=2))
(out/'Layer_Notes.txt').write_text('Nyeri prepared:1,067 records. Review:2,021 including the849-record updated Sheet5. Reference:891 including806 superseded Sheet5 source geometries. These are candidate/reference representations, not certified unique legal parcels. The83-record inset convenience subset was not appended again. Source coordinates and attributes were preserved, except the806 archived old Sheet5 records are explicitly marked SUPERSEDED in this new export. Originals were untouched. Keep each .shp/.shx/.dbf/.prj/.cpg group together. Do not merge references into active layers. No snapping, clipping, new parcel IDs, legal dates, RTK adjustment or gap-free topology certification is implied. See data/provenance and accompanying methods.\n')
print(json.dumps(outputs))
