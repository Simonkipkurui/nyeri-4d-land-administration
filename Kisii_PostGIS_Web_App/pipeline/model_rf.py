"""Small reproducible Random Forest demonstration using WorldCover 2020 proxy labels.

Spatial split is fixed from grid coordinates BEFORE sampling or fitting. No RTK input.
The saved model is produced locally, never loaded from arbitrary user uploads.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import sys
import numpy as np
import joblib
import rasterio
from scipy.ndimage import minimum_filter, maximum_filter
from scipy.spatial import cKDTree
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, cohen_kappa_score, confusion_matrix, precision_recall_fscore_support
import sklearn

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eo_pipeline as eo

FEATURE_NAMES = ['B02','B03','B04','B08','NDVI','GNDVI','visible_brightness']
PROXY = 'Agreement with ESA WorldCover 2020 v100 proxy labels; NOT independent GNSS/cadastral accuracy or 2025 ground truth.'
CLASSES = {10:('Tree cover','#006400'),20:('Shrubland','#FFBB22'),30:('Grassland','#FFFF4C'),
           40:('Cropland','#F096FF'),50:('Built-up','#FA0000'),60:('Bare / sparse vegetation','#B4B4B4'),
           70:('Snow and ice','#F0F0F0'),80:('Permanent water bodies','#0064C8'),
           90:('Herbaceous wetland','#0096A0'),95:('Mangroves','#00CF75'),100:('Moss and lichen','#FAE6A0')}
SEED = 42


def spatial_split(height, width, block_pixels=50, guard_pixels=5, seed=SEED):
    """500m blocks, 50m removed at each side, ~>=100m train/holdout separation.

    Assignment depends only on grid shape/seed, never reflectance or class labels.
    Returns 0=excluded, 1=train-block interior, 2=holdout-block interior.
    """
    if block_pixels<=2*guard_pixels:raise ValueError('Guard must leave nonempty block interiors')
    rr,cc=np.indices((height,width))
    nx=(width+block_pixels-1)//block_pixels
    block=(rr//block_pixels)*nx+cc//block_pixels
    ids=np.unique(block)
    if len(ids)<4:raise ValueError('Need at least four spatial blocks')
    rng=np.random.default_rng(seed)
    hold=np.sort(rng.choice(ids,size=max(1,round(len(ids)*.25)),replace=False))
    train=np.setdiff1d(ids,hold)
    interior=((rr%block_pixels>=guard_pixels)&(rr%block_pixels<block_pixels-guard_pixels)&
              (cc%block_pixels>=guard_pixels)&(cc%block_pixels<block_pixels-guard_pixels))
    split=np.zeros((height,width),dtype='uint8')
    split[interior & np.isin(block,train)]=1
    split[interior & np.isin(block,hold)]=2
    return split,{'block_pixels':block_pixels,'block_size_m':block_pixels*10,'guard_each_side_m':guard_pixels*10,
                  'seed':seed,'holdout_block_fraction':.25,'train_block_ids':train.tolist(),
                  'holdout_block_ids':hold.tolist(),'split_assigned_from':'grid geometry only; before labels, sampling or fitting'}


def sample_indices(y, valid, split, max_train=9000, max_test=3000, seed=SEED):
    rng=np.random.default_rng(seed)
    tr=np.flatnonzero(valid.ravel()&(split.ravel()==1))
    te=np.flatnonzero(valid.ravel()&(split.ravel()==2))
    if len(tr)>max_train:tr=rng.choice(tr,max_train,replace=False)
    if len(te)>max_test:te=rng.choice(te,max_test,replace=False)
    if len(tr)<200 or len(te)<100:raise ValueError('Insufficient spatially separated proxy samples')
    if len(np.unique(y.ravel()[tr]))<2:raise ValueError('Proxy training samples contain fewer than two classes')
    return np.sort(tr),np.sort(te)


def metrics_for(y_true, y_pred, label_ids):
    p,r,f,s=precision_recall_fscore_support(y_true,y_pred,labels=label_ids,zero_division=0)
    per={str(c):{'class_name':CLASSES[int(c)][0],'precision':float(p[i]),'recall':float(r[i]),
                'f1':float(f[i]),'support':int(s[i])} for i,c in enumerate(label_ids)}
    present=s>0
    return {'metric_interpretation':PROXY,'accuracy':float(accuracy_score(y_true,y_pred)),
            'cohen_kappa':float(cohen_kappa_score(y_true,y_pred,labels=label_ids)),
            'macro_f1_supported_classes':float(f[present].mean()),
            'confusion_matrix_labels':[int(c) for c in label_ids],
            'confusion_matrix_rows':'WorldCover proxy class','confusion_matrix_columns':'RF predicted class',
            'confusion_matrix':confusion_matrix(y_true,y_pred,labels=label_ids).tolist(),
            'per_class':per,'zero_division_policy':'Undefined precision/recall set to 0; absent proxy support must not be read as measured recall.'}


def predict_chunks(model, feat, valid, chunk=20000):
    pred=np.zeros(valid.shape,dtype='uint8')
    confidence=np.full(valid.shape,np.nan,dtype='float32')
    idx=np.flatnonzero(valid.ravel())
    # Small AOI features only, never full-tile data.
    x=np.moveaxis(feat,0,-1).reshape(-1,feat.shape[0])
    for start in range(0,len(idx),chunk):
        take=idx[start:start+chunk]
        proba=model.predict_proba(x[take])
        winner=proba.argmax(axis=1)
        pred.ravel()[take]=model.classes_[winner]
        confidence.ravel()[take]=proba[np.arange(len(take)),winner]
    return pred,confidence


def add_layer(ctx,layer_id,title,values,colors,kind,date_range,legend):
    rgba=np.zeros((4,ctx.height,ctx.width),dtype='uint8')
    for code,color in colors.items():
        rgb=tuple(int(color.lstrip('#')[i:i+2],16) for i in (0,2,4))
        for ch,val in enumerate((*rgb,225)):rgba[ch,values==code]=val
    fn=layer_id+'.png'
    bounds=eo.geographic_rgba(ctx,rgba,fn)
    data=eo.read_json(ctx.out/'layers.json')
    data['layers']=[l for l in data['layers'] if l['id']!=layer_id]
    data['layers'].append({'id':layer_id,'title':title,'image':fn,'bounds_wgs84':bounds,'kind':kind,
                           'date_range':date_range,'legend':legend,'status':'completed'})
    eo.write_json(ctx.out/'layers.json',data)


def run(ctx):
    pending={'state':'pending','metric_interpretation':PROXY,
             'reason':'No fitted scores until legitimate WorldCover labels, spatial split and fitting succeed.'}
    eo.write_json(ctx.out/'model_metrics.json',pending)
    try:
        split,split_info=spatial_split(ctx.height,ctx.width)
        split[~ctx.mask]=0
        split_info.update({'signature':ctx.signature,'assigned_at':eo.now(),'pixel_values':{'0':'guard/outside','1':'train','2':'holdout'},
                           'minimum_nominal_train_holdout_distance_m':100})
        eo.tif(ctx,'rf_spatial_split.tif',split,['0 excluded, 1 train, 2 holdout'],nodata=0)
        split_info['split_raster_sha256']=eo.sha(ctx.out/'rf_spatial_split.tif')
        eo.write_json(ctx.out/'rf_split.json',split_info) # persisted BEFORE label sampling and fitting
        label_path=ctx.out/'worldcover_2020.tif'
        if label_path.exists():
            with rasterio.open(label_path) as src:labels=src.read(1)
            source=eo.read_json(ctx.out/'worldcover_source.json')
            if source['signature']!=ctx.signature:raise ValueError('Stale WorldCover labels')
        else:
            c=eo.client()
            items=list(c.search(collections=['esa-worldcover'],intersects=eo.mapping(ctx.aoi_wgs),
                                datetime='2020-01-01T00:00:00Z/2020-12-31T23:59:59Z',max_items=12).items())
            items=[i for i in items if i.properties.get('esa_worldcover:product_version')=='1.0.0'
                   and str(i.properties.get('start_datetime','')).startswith('2020')]
            if not items:raise ValueError('ESA WorldCover 2020 v100 labels unavailable in permitted catalogue')
            labels=np.zeros((ctx.height,ctx.width),dtype='uint8');sources=[]
            for item in items:
                arr,info=eo.bounded_read(item.assets['map'].href,ctx,categorical=True)
                labels[arr!=0]=arr[arr!=0]
                d=item.to_dict()
                for a in d['assets'].values():a['href']=eo.unsigned(a['href'])
                for l in d['links']:
                    if 'href' in l:l['href']=eo.unsigned(l['href'])
                fn='worldcover_'+item.id+'_item.json';eo.write_json(ctx.out/fn,d)
                sources.append({'item_id':item.id,'item_file':fn,'start_datetime':item.properties['start_datetime'],
                                'end_datetime':item.properties['end_datetime'],'product_version':'1.0.0','read':info})
            labels[~ctx.mask]=0
            eo.tif(ctx,'worldcover_2020.tif',labels,['WorldCover2020 v100 proxy land cover'],nodata=0)
            source={'signature':ctx.signature,'collection':'esa-worldcover','product_year':2020,'product_version':'v100 (1.0.0)',
                    'retrieved_at':eo.now(),'sources':sources,'license':'CC-BY-4.0',
                    'attribution':'ESA WorldCover 10m 2020 v100, ESA / WorldCover Consortium; hosted by Microsoft Planetary Computer.',
                    'class_mapping':{str(k):{'name':v[0],'color':v[1]} for k,v in CLASSES.items()},
                    'proxy_limitation':'WorldCover itself uses Sentinel-1/2 and has map errors; shared sensor evidence is not independent ground truth.'}
            eo.write_json(ctx.out/'worldcover_source.json',source)
        with np.load(ctx.out/'composite_2020.npz',allow_pickle=False) as z:feat=eo.features(z['reflectance'])
        # Exclude mixed/edge proxy cells after nearest-neighbour reprojection.
        homogeneous=(minimum_filter(labels,size=3,mode='constant',cval=0)==maximum_filter(labels,size=3,mode='constant',cval=0))
        valid=np.all(np.isfinite(feat),axis=0)&np.isin(labels,list(CLASSES))&homogeneous&ctx.mask
        tr,te=sample_indices(labels,valid,split)
        x=np.moveaxis(feat,0,-1).reshape(-1,len(FEATURE_NAMES));y=labels.ravel()
        # Preserve exact samples and separation provenance, so random seeds alone are not the only audit evidence.
        np.savez_compressed(ctx.out/'rf_samples.npz',train_flat_indices=tr,holdout_flat_indices=te,
                            train_labels=y[tr],holdout_labels=y[te])
        trxy=np.column_stack(np.unravel_index(tr,labels.shape))*10
        texy=np.column_stack(np.unravel_index(te,labels.shape))*10
        minimum_separation=float(cKDTree(trxy).query(texy,k=1)[0].min())
        if minimum_separation<100:raise ValueError('Spatial separation guard failed')
        model=RandomForestClassifier(n_estimators=100,n_jobs=1,random_state=SEED,max_depth=18,
                                      min_samples_leaf=3,class_weight='balanced_subsample',max_features='sqrt')
        print('FIT RF',len(tr),'train',len(te),'holdout',flush=True)
        model.fit(x[tr],y[tr])
        yp=model.predict(x[te])
        label_ids=sorted(set(int(v) for v in np.concatenate([y[tr],y[te],yp])))
        report=metrics_for(y[te],yp,label_ids)
        report.update({'state':'completed','fitted_at':eo.now(),'source_label_product':source,
                       'train_n':len(tr),'holdout_n':len(te),'sample_cap_total':12000,
                       'train_class_counts':{str(k):int(v) for k,v in zip(*np.unique(y[tr],return_counts=True))},
                       'sampling':'Uniform bounded random samples within eligible train/holdout block interiors; holdout not class-balanced.',
                       'feature_names':FEATURE_NAMES,'feature_importances':model.feature_importances_.tolist(),
                       'hyperparameters':model.get_params(),'hyperparameter_tuning':'None; predeclared defaults, no holdout tuning.',
                       'spatial_split':split_info,'actual_sample_minimum_separation_m':minimum_separation,
                       'proxy_homogeneity_filter':'3x3 same-class neighbourhood on 10m projected label grid',
                       'training_epoch':'2020 Jan–Mar; labels describe full 2020, not exact image dates',
                       'sklearn_version':sklearn.__version__,'signature':ctx.signature,
                       'limitations':[PROXY,'Spatial holdout is local AOI block generalization only, not independent ground truth.',
                           'No temporal validation; 2025 predictions are unvalidated proxy-class candidates.',
                           'Proxy edge filtering and sparse classes make this easier/different than full-scene ground validation.',
                           'Different S2 sensor/baseline processing and seasonal dates can cause spurious change.',
                           'No RTK points, inferred codes, legal parcel IDs or undated local raster used as labels.']})
        joblib.dump({'model':model,'feature_names':FEATURE_NAMES,'signature':ctx.signature,
                     'interpretation':PROXY},ctx.out/'rf_worldcover_proxy.joblib',compress=3)
        report['model_sha256']=eo.sha(ctx.out/'rf_worldcover_proxy.joblib')
        report['samples_sha256']=eo.sha(ctx.out/'rf_samples.npz')
        predictions={}
        legend=[{'color':v[1],'label':v[0]} for k,v in CLASSES.items() if k in label_ids]
        colors={k:v[1] for k,v in CLASSES.items()}
        add_layer(ctx,'worldcover_2020','ESA WorldCover 2020 proxy labels',labels,colors,'proxy_labels',
                  ['2020-01-01','2020-12-31'],legend)
        for epoch in eo.EPOCHS:
            with np.load(ctx.out/f'composite_{epoch}.npz',allow_pickle=False) as z:ft=eo.features(z['reflectance'])
            pv=np.all(np.isfinite(ft),axis=0)&ctx.mask
            pred,conf=predict_chunks(model,ft,pv)
            predictions[epoch]=(pred,conf)
            eo.tif(ctx,f'rf_lulc_{epoch}.tif',pred,['RF WorldCover-proxy class; not validated cadastral truth'],nodata=0)
            eo.tif(ctx,f'rf_confidence_{epoch}.tif',conf,['Maximum RF class probability; not calibrated uncertainty'])
            ep=eo.read_json(ctx.out/f'epoch_{epoch}.json');dates=sorted(ep['actual_dates'])
            add_layer(ctx,'rf_lulc_'+epoch,f'{epoch} RF proxy-class prediction',pred,colors,'lulc',[dates[0],dates[-1]],legend)
        p0,c0=predictions['2020'];p1,c1=predictions['2025']
        confident=(p0>0)&(p1>0)&(c0>=.6)&(c1>=.6)
        change=np.full(labels.shape,255,dtype='uint8');change[confident]=0;change[confident&(p0!=p1)]=1
        eo.tif(ctx,'rf_lulc_change.tif',change,['0 same predicted class, 1 candidate difference, 255 insufficient confidence/data'],nodata=255)
        add_layer(ctx,'rf_lulc_change','RF candidate class differences (unvalidated)',change,{0:'#a8c3cc',1:'#a85685'},
                  'lulc_change',['2020-01-01','2025-03-31'],[{'color':'#a8c3cc','label':'Same predicted proxy class'},
                  {'color':'#a85685','label':'Different proxy class; both RF probabilities ≥0.60'}])
        report['candidate_change']={'minimum_uncalibrated_probability_both_epochs':.60,
                    'eligible_joint_pixels':int(confident.sum()),'eligible_aoi_fraction':float(confident.sum()/ctx.mask.sum()),
                    'different_class_fraction':float((p0[confident]!=p1[confident]).mean()) if confident.any() else None,
                    'interpretation':'Differences between RF proxy-class predictions, NOT verified land-use or cadastral changes.'}
        eo.write_json(ctx.out/'model_metrics.json',report)
        print('RF METRICS',json.dumps({k:report[k] for k in ['accuracy','cohen_kappa','macro_f1_supported_classes','train_n','holdout_n','actual_sample_minimum_separation_m','candidate_change']}),flush=True)
    except Exception as exc:
        pending['reason']=type(exc).__name__+': '+eo.safe_error(exc)
        eo.write_json(ctx.out/'model_metrics.json',pending)
        raise
