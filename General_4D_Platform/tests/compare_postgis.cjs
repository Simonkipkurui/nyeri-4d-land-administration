// In-memory fixture only. NODE_PATH can point to existing reviewed local dependencies.
const assert = require('node:assert/strict');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {PGlite} = require('@electric-sql/pglite');
const {postgis} = require('@electric-sql/pglite-postgis');
const modulePath = path.resolve(__dirname, '../app/parcel_comparison.py');
const [identities, measure] = JSON.parse(execFileSync(process.env.PYTHON || 'python', [
  '-I', '-B', '-c', 'import json,runpy,sys; m=runpy.run_path(sys.argv[1]); print(json.dumps([m["IDENTITIES"],m["MEASURE"]]))', modulePath
], {encoding:'utf8'}));

// Translate placeholder syntax, not values; all values remain driver-bound.
function bound(sql, params) {
  const names = [];
  const text = sql.replace(/%\((\w+)\)s/g, (_, name) => {
    assert(Object.hasOwn(params, name));
    if (!names.includes(name)) names.push(name);
    return '$' + (names.indexOf(name) + 1);
  });
  return [text, names.map(n => params[n])];
}

async function main() {
  const db = new PGlite({extensions:{postgis}});
  try {
    // Relaxed geometry typmod deliberately allows corrupt/unsupported fixtures.
    await db.exec(`CREATE EXTENSION postgis; CREATE SCHEMA research_data;
      CREATE TABLE research_data.parcels(dataset_id text, uid text, properties jsonb, geom geometry, PRIMARY KEY(dataset_id,uid));
      CREATE TABLE research_data.reference_representations(LIKE research_data.parcels INCLUDING ALL);
      CREATE ROLE comparison_reader; GRANT USAGE ON SCHEMA research_data TO comparison_reader;
      GRANT SELECT ON ALL TABLES IN SCHEMA research_data TO comparison_reader;`);
    for (const [dataset, srid] of [['fixture-a',32737],['fixture-b',32736]]) {
      const rects = [['A',0,0,20,10],['B',5,0,15,20],['same-outline',0,0,20,10],
        ['touch',20,0,30,10],['away',30,0,40,10],['inside',2,2,4,4]];
      for (const [uid,x0,y0,x1,y1] of rects) {
        const table = uid==='B' ? 'reference_representations' : 'parcels';
        await db.query(`INSERT INTO research_data.${table} VALUES($1,$2,$3,
          ST_Transform(ST_MakeEnvelope($4,$5,$6,$7,$8),4326))`,
          [dataset,uid,JSON.stringify({map_sheet:uid==='B'?'sheet-b':'sheet-a', parcel_id:'repeated-label',
            source:'fixture',dataset_version:'synthetic',source_attributes:{INSET:'inset-fixture'}}),
          500000+x0,9900000+y0,500000+x1,9900000+y1,srid]);
      }
    }
    await db.exec(`INSERT INTO research_data.parcels VALUES
      ('fixture-a','bad','{}','SRID=4326;POLYGON((36 -1,36.1 -1.1,36.1 -1,36 -1.1,36 -1))'),
      ('fixture-a','empty','{}','SRID=4326;POLYGON EMPTY'),('fixture-a','point','{}','SRID=4326;POINT(36 -1)'),
      ('fixture-a','collection','{}','SRID=4326;GEOMETRYCOLLECTION(POINT(36 -1))'),
      ('fixture-a','wrong-srid','{}','SRID=3857;POLYGON((0 0,0 1,1 1,0 0))'),
      ('fixture-a','outside','{}','SRID=4326;POLYGON((300 0,301 1,300 1,300 0))'),
      ('fixture-a','missing-geom','{}',null), ('fixture-b','other-only','{}',null);
      INSERT INTO research_data.parcels SELECT dataset_id,'multi','{}',ST_Multi(geom) FROM research_data.parcels WHERE uid='A';
      INSERT INTO research_data.parcels SELECT dataset_id,'duplicate','{}',geom FROM research_data.parcels WHERE uid='A';
      INSERT INTO research_data.reference_representations SELECT dataset_id,'duplicate','{}',geom FROM research_data.parcels WHERE uid='A';`);
    const version = (await db.query('SELECT PostGIS_Version() AS version')).rows[0].version;
    async function readOnly(fn) {
      await db.transaction(async tx => {
        await tx.exec('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY; SET LOCAL ROLE comparison_reader');
        assert.equal((await tx.query('SHOW transaction_read_only')).rows[0].transaction_read_only,'on');
        await fn(tx);
      });
    }
    let checks = 0;
    const bind = (dataset, first, second, srid) => ({dataset,first,second,srid,zone:`+zone=${srid%100}`});
    const rows = async (tx,sql,p) => (await tx.query(...bound(sql,p))).rows;
    await readOnly(async tx => {
      for (const [dataset,srid] of [['fixture-a',32737],['fixture-b',32736]]) {
        const comparisons = [['A','B',200,200,100,100,100],['B','A',200,200,100,100,100],
          ['A','same-outline',200,200,0,0,200],['A','touch',200,100,200,100,0],['A','away',200,100,200,100,0],
          ['A','inside',200,4,196,0,4],['inside','A',4,200,0,196,4],['multi','B',200,200,100,100,100]];
        for (const [a,b,...want] of comparisons) {
          const [r]=await rows(tx,measure,bind(dataset,a,b,srid)); assert.equal(r.verified,true);
          ['area_a_m2','area_b_m2','a_only_m2','b_only_m2','overlap_m2'].forEach((key,i) => {
            assert.equal(typeof r[key],'number'); assert(Math.abs(r[key]-want[i])<1e-5, `${srid}: ${a}/${b}: ${key}`);
          }); checks++;
        }
      }
      for (const uid of ['empty','bad','point','collection','wrong-srid','outside','missing-geom']) {
        const [r]=await rows(tx,measure,bind('fixture-a','A',uid,32737)); assert.equal(r.verified,true);
        assert(Object.entries(r).every(([key,x]) => key==='verified'||x===null)); checks++;
      }
      const lookup = (a,b) => rows(tx,identities,bind('fixture-a',a,b,32737));
      const ids=await lookup('A','B'); assert.equal(ids.length,2);
      const ref=ids.find(r=>r.uid==='B'); assert.equal(ref.representation,'reference'); assert.equal(ref.map_sheet,'sheet-b');
      assert.equal(ref.source,'fixture'); assert.equal(ref.inset,'inset-fixture'); assert.equal(ref.dataset_version,'synthetic');
      assert.equal(ref.parcel_id,ids.find(r=>r.uid==='A').parcel_id); checks++;
      for (const uid of ['other-only','unknown',"quoted' literal"]) {
        assert.deepEqual((await lookup('A',uid)).map(r=>r.uid),['A']); checks++;
      }
      assert.equal((await lookup('duplicate','B')).length,3); checks++;
    });
    // Mutate only this disposable fixture's CRS catalog, never a configured DB.
    await db.exec("UPDATE spatial_ref_sys SET proj4text = replace(proj4text,'+units=m','+units=ft') WHERE srid=32737");
    await readOnly(async tx => {
      const [r]=await rows(tx,measure,bind('fixture-a','A','B',32737)); assert.equal(r.verified,false);
      assert(Object.entries(r).every(([key,x]) => key==='verified'||x===null)); checks++;
    });
    console.log(`PASS: ${checks} SQL fixture cases; PostGIS ${version}; readonly comparison_reader.`);
  } finally { await db.close(); }
}
main().catch(e => { console.error(e); process.exitCode=1; });
