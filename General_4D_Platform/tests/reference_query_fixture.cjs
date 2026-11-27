// Private, in-memory PostGIS fixture for test_reference_candidates.py. No listener or DSN.
const {createInterface} = require('node:readline');
const {PGlite} = require('@electric-sql/pglite');
const {postgis} = require('@electric-sql/pglite-postgis');

async function main() {
  const lines = createInterface({input: process.stdin, crlfDelay: Infinity})[Symbol.asyncIterator]();
  const db = new PGlite({extensions: {postgis}});
  try {
    const data = JSON.parse((await lines.next()).value);
    await db.exec(`CREATE EXTENSION postgis; CREATE SCHEMA research_data;
      CREATE TABLE research_data.parcels(dataset_id text, uid text, properties jsonb NOT NULL,
          geom geometry(Geometry,4326) NOT NULL, PRIMARY KEY(dataset_id,uid));
      CREATE TABLE research_data.reference_representations (LIKE research_data.parcels INCLUDING ALL);
      CREATE ROLE archive_reader; GRANT USAGE ON SCHEMA research_data TO archive_reader;
      GRANT SELECT ON ALL TABLES IN SCHEMA research_data TO archive_reader;`);
    for (const table of ['parcels', 'reference_representations']) {
      await db.query(`INSERT INTO research_data.${table}
        SELECT f->>0, f->>1, f->2, ST_GeomFromGeoJSON(f->3) FROM jsonb_array_elements($1::jsonb) f`,
        [JSON.stringify(data[table])]);
    }
    await db.exec('SET ROLE archive_reader');
    console.log('true');
    for await (const line of lines) {
      const [sql, params] = JSON.parse(line);
      if (/^SELECT\b/i.test(sql) && (await db.query('SHOW transaction_read_only')).rows[0].transaction_read_only !== 'on') {
        throw Error('Read outside a read-only transaction');
      }
      // Translate driver placeholders only. UIDs, context strings and limits remain bound values.
      const values = [];
      const text = sql.replace(/%\((\w+)\)s/g, (_, key) => {
        if (!Object.hasOwn(params, key)) throw Error('Missing binding');
        values.push(params[key]); return '$' + values.length;
      });
      console.log(JSON.stringify((await db.query(text, values)).rows));
    }
  } finally { await db.close(); }
}
// Never print driver diagnostics: optional local source records may be bound.
main().catch(() => { console.error('Archive query fixture failed'); process.exitCode = 1; });
