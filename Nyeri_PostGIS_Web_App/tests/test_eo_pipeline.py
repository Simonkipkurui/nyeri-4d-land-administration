"""Numerical and generated-output checks. Offline: no network, no RTK labels."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pytest
import rasterio
from PIL import Image
from rasterio.transform import from_origin
from scipy.spatial import cKDTree
from sklearn.ensemble import RandomForestClassifier

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'pipeline'))
import eo_pipeline as eo
import model_rf as rf


def xml(baseline='05.11', offsets=True, quant=10000):
    vals=''.join(f'<BOA_ADD_OFFSET band_id="{b}">-1000</BOA_ADD_OFFSET>' for b in eo.BAND_IDS.values()) if offsets else ''
    return f'<root><PROCESSING_BASELINE>{baseline}</PROCESSING_BASELINE><BOA_QUANTIFICATION_VALUE>{quant}</BOA_QUANTIFICATION_VALUE>{vals}</root>'


def test_product_metadata_not_acquisition_date():
    r=eo.radiometry_from_xml('05.11',xml())
    assert r['add_offsets_dn']['B08']==-1000
    assert r['quantification']==10000
    old=eo.radiometry_from_xml('02.12',xml('02.12',False))
    assert all(v==0 for v in old['add_offsets_dn'].values())


@pytest.mark.parametrize('baseline,content',[
    ('05.11',xml('05.00')),('05.11',xml(offsets=False)),('02.12',xml('02.12')),
    ('05.11',xml(quant=0)),('05.11','<root/>')])
def test_bad_metadata_fails_closed(baseline,content):
    with pytest.raises(ValueError):eo.radiometry_from_xml(baseline,content)


def test_nodata_before_clipping_and_equivalent_baselines():
    old=eo.harmonize(np.array([0,500,2000,3000],dtype='uint16'),0,10000)
    new=eo.harmonize(np.array([0,1500,3000,4000],dtype='uint16'),-1000,10000)
    np.testing.assert_allclose(old,new,equal_nan=True)
    assert np.isnan(new[0])
    assert eo.harmonize(np.array([800],dtype='uint16'),-1000,10000)[0]==0


def test_scl_exclusions_and_common_band_nodata():
    scl=np.array([[0,1,2,3,4,5,6,7,8,9,10,11]],dtype='uint8')
    bands=np.ones((4,1,12),dtype='float32')
    valid=eo.clear_mask(scl,bands,np.ones_like(scl,dtype=bool),buffer_pixels=0)
    assert np.flatnonzero(valid).tolist()==[4,5,6]
    bands[1,0,5]=np.nan
    valid=eo.clear_mask(scl,bands,np.ones_like(scl,dtype=bool),buffer_pixels=0)
    assert np.flatnonzero(valid).tolist()==[4,6]


def test_cloud_mask_buffer():
    scl=np.full((9,9),4,dtype='uint8');scl[4,4]=9
    v=eo.clear_mask(scl,np.ones((4,9,9)),np.ones((9,9),bool))
    assert not v[4,2] and not v[4,6] and v[4,7]


def test_composite_requires_two_common_observations():
    a=np.ones((4,2,2),dtype='float32');b=a*3;c=a*5
    b[:,0,0]=np.nan;c[:,0,0]=np.nan
    # One bad band excludes an entire observation, not just that band's count.
    a[0,1,1]=np.nan
    med,count=eo.composite_arrays([a,b,c])
    assert count.tolist()==[[1,3],[3,2]]
    assert np.isnan(med[:,0,0]).all()
    np.testing.assert_allclose(med[:,1,1],4)


def test_features_known_ratios_and_zero_division():
    b=np.array([[[.1,0]],[[.2,0]],[[.25,0]],[[.75,0]]],dtype='float32')
    ft=eo.features(b)
    assert ft.shape==(7,1,2)
    assert ft[4,0,0]==pytest.approx(.5)
    assert ft[5,0,0]==pytest.approx(.55/.95)
    assert np.isnan(ft[4,0,1])


@pytest.mark.parametrize('n,total,area',[(8,8,1000),(9,20,2000),(0,0,0),(9,9,899)])
def test_insufficient_parcels_never_get_change_scores(n,total,area):
    s=eo.parcel_stat(n,total,area,np.ones(n))
    assert s['flag']=='insufficient_data'
    assert s['changed_fraction'] is None and s['mean_ndvi_change'] is None


def test_exploratory_parcel_thresholds():
    vals=np.array([-.3]*3+[.01]*6)
    s=eo.parcel_stat(9,10,1000,vals)
    assert s['flag']=='eo_change_candidate' and s['changed_fraction']==pytest.approx(1/3)
    assert s['coverage_fraction']==.9
    s=eo.parcel_stat(10,10,1000,np.zeros(10))
    assert s['flag']=='no_threshold_exceedance'


def test_spatial_split_fixed_before_labels_and_guarded():
    a,meta=rf.spatial_split(180,200)
    b,_=rf.spatial_split(180,200)
    np.testing.assert_array_equal(a,b)
    assert not set(meta['train_block_ids'])&set(meta['holdout_block_ids'])
    tr=np.column_stack(np.where(a==1))*10;te=np.column_stack(np.where(a==2))*10
    assert cKDTree(tr).query(te)[0].min()>=100


def test_spatial_sampling_caps_and_separation():
    split,_=rf.spatial_split(200,200)
    labels=np.where(np.indices(split.shape)[1]%2,10,40).astype('uint8')
    valid=np.ones_like(split,bool)
    tr,te=rf.sample_indices(labels,valid,split)
    assert len(tr)<=9000 and len(te)<=3000
    assert np.all(split.ravel()[tr]==1) and np.all(split.ravel()[te]==2)
    assert not set(tr)&set(te)


def test_unsuitable_proxy_not_fitted():
    split,_=rf.spatial_split(100,100)
    with pytest.raises(ValueError):rf.sample_indices(np.full((100,100),10),np.ones((100,100),bool),split)


def test_actual_metrics_not_placeholders():
    out=rf.metrics_for(np.array([10,10,40,40]),np.array([10,40,40,40]),[10,40])
    assert out['accuracy']==.75
    assert out['cohen_kappa']==.5
    assert out['confusion_matrix']==[[1,1],[0,2]]
    assert 'proxy' in out['metric_interpretation']


def test_chunked_prediction_matches_direct():
    rng=np.random.default_rng(10)
    x=rng.random((100,7));y=np.where(x[:,0]>.5,10,40)
    model=RandomForestClassifier(n_estimators=5,n_jobs=1,random_state=1).fit(x,y)
    feat=x.reshape(10,10,7).transpose(2,0,1).astype('float32')
    valid=np.ones((10,10),bool);valid[0,0]=False
    pred,conf=rf.predict_chunks(model,feat,valid,chunk=7)
    np.testing.assert_array_equal(pred[valid],model.predict(x)[1:])
    assert pred[0,0]==0 and np.isnan(conf[0,0])


def test_signed_url_redaction():
    url='https://account.blob.core.windows.net/container/file.tif?st=secret&sig=secret&se=secret'
    assert eo.unsigned(url).endswith('/file.tif')
    assert 'secret' not in eo.safe_error(ValueError('Read failed '+url))


def test_bounded_signer_uses_finite_timeout_and_memory_cache(monkeypatch):
    seen=[]
    class Response:
        def raise_for_status(self):pass
        def json(self):return {'expiry':'2099-01-01T00:00:00Z','token':'sig=test-only'}
    def get(self,url,**kwargs):
        seen.append((url,kwargs));return Response()
    monkeypatch.setattr(eo.requests.Session,'get',get)
    eo._TOKEN_CACHE.clear()
    url='https://example.blob.core.windows.net/container/a.tif'
    assert eo.bounded_sign(url).endswith('?sig=test-only')
    eo.bounded_sign(url)
    assert len(seen)==1 and seen[0][1]['timeout']==(15,35)
    eo._TOKEN_CACHE.clear()


def test_bounded_signer_rejects_non_pc_azure_shape():
    with pytest.raises(ValueError):eo.bounded_sign('http://localhost/secret')


def test_true_geographic_overlay_alpha(tmp_path):
    ctx=SimpleNamespace(crs='EPSG:32737',bounds=[270000,9953000,270100,9953100],
                        transform=from_origin(270000,9953100,10,10),width=10,height=10,out=tmp_path)
    rgba=np.zeros((4,10,10),dtype='uint8');rgba[0,2:8,2:8]=255;rgba[3,2:8,2:8]=255
    bb=eo.geographic_rgba(ctx,rgba,'test.png')
    assert 36<bb[0]<38 and -1<bb[1]<0
    image=np.array(Image.open(tmp_path/'test.png'))
    assert image.shape==(10,10,4) and image[:,:,3].max()==255 and image[:,:,3].min()==0


def test_expansion_needs_rationale():
    with pytest.raises(ValueError,match='expansion-reason'):
        eo.catalogue(None,n=4)


DATA=ROOT/'data'/'eo'
@pytest.mark.skipif(not (DATA/'model_metrics.json').exists(),reason='Real EO run not present')
def test_delivered_rasters_share_manifest_grid():
    g=json.loads((DATA/'grid.json').read_text())
    for p in DATA.glob('*.tif'):
        with rasterio.open(p) as src:
            assert str(src.crs)==g['crs'],p.name
            assert src.width==g['width'] and src.height==g['height']
            assert list(src.transform)[:6]==g['transform']
            assert src.nodata is not None


@pytest.mark.skipif(not (DATA/'change_metrics.json').exists(),reason='Real EO run not present')
def test_delivered_signal_uid_set_and_insufficient_safeguards():
    parcels=json.loads((ROOT/'data'/'parcels.geojson').read_text())
    sig=json.loads((DATA/'parcel_signals.json').read_text())['by_uid']
    assert set(sig)=={f['properties']['uid'] for f in parcels['features']}
    for s in sig.values():
        assert 0<=s['coverage_fraction']<=1
        if s['flag']=='insufficient_data':assert s['changed_fraction'] is None and s['mean_ndvi_change'] is None


@pytest.mark.skipif(not (DATA/'selection.json').exists(),reason='Real EO run not present')
def test_delivered_metadata_has_no_sas_tokens():
    for p in DATA.iterdir():
        if p.suffix in {'.json','.xml'}:
            text=p.read_text(encoding='utf-8')
            assert '?sv=' not in text and '&sig=' not in text and '?sig=' not in text,p.name


@pytest.mark.skipif(not (DATA/'model_metrics.json').exists(),reason='Real EO run not present')
def test_delivered_real_proxy_metrics_consistent():
    m=json.loads((DATA/'model_metrics.json').read_text())
    assert m['state']=='completed'
    cm=np.array(m['confusion_matrix'])
    assert cm.sum()==m['holdout_n']
    assert np.trace(cm)/cm.sum()==pytest.approx(m['accuracy'])
    assert m['train_n']+m['holdout_n']<=12000
    assert m['actual_sample_minimum_separation_m']>=100
    assert set(m['spatial_split']['train_block_ids']).isdisjoint(m['spatial_split']['holdout_block_ids'])


@pytest.mark.skipif(not (DATA/'change_metrics.json').exists(),reason='Real EO run not present')
def test_delivered_aoi_coverage_numerics():
    ctx=eo.Context(ROOT/'data')
    joint=None
    for year in eo.EPOCHS:
        ep=json.loads((DATA/f'epoch_{year}.json').read_text())
        with np.load(DATA/f'composite_{year}.npz',allow_pickle=False) as z:
            valid=np.all(np.isfinite(z['reflectance']),axis=0)&ctx.mask
            assert np.all(z['count'][valid]>=2)
        assert ep['valid_pixels']==valid.sum()
        assert ep['coverage_fraction']==pytest.approx(valid.sum()/ctx.mask.sum())
        joint=valid if joint is None else joint&valid
    change=json.loads((DATA/'change_metrics.json').read_text())
    assert change['joint_valid_pixels']==joint.sum()


@pytest.mark.skipif(not (DATA/'model_metrics.json').exists(),reason='Real EO run not present')
def test_layers_are_real_rgba_and_whitelisted():
    status=json.loads((DATA/'status.json').read_text())
    layers=json.loads((DATA/'layers.json').read_text())['layers']
    assert len(layers)>=7
    for layer in layers:
        assert layer['image'] in status['files']
        assert Image.open(DATA/layer['image']).mode=='RGBA'
        x0,y0,x1,y1=layer['bounds_wgs84']
        assert -180<=x0<x1<=180 and -90<=y0<y1<=90
