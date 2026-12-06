"""Objective 3 addition 13: land value records after ISO 19152-4:2025 (LADM Part 4, valuation information), December 2026.

Values (market, rating, compensation, land value index) and transaction prices are recorded per parcel with their date,
method and source document. Both are bitemporal: the value date says when a value applied; the recorded time says when the
platform knew it, so "as recorded on" works for values as it does for boundaries. The platform never estimates a value.
Sales statistics are computed only from recorded sales. Transaction prices are shown to registrars and administrators.
"""
import re, datetime as dt
from statistics import median
from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field

RANK = {'public': 0, 'citizen': 1, 'surveyor': 2, 'registrar': 3, 'admin': 4}
TCODE = {'Nyeri': 'NY', 'Kisii': 'KS', 'Kitale': 'KT'}; CODET = {v: k for k, v in TCODE.items()}
UTM = {'Nyeri': 32737, 'Kisii': 32736, 'Kitale': 32636}
PARCEL_RE = re.compile(r'^P-(NY|KS|KT)-(\w+)-(\d+)$')
PER_M2 = {'whole_parcel': None, 'per_m2': 1.0, 'per_hectare': 10000.0, 'per_acre': 4046.8564224}
NOTE = ('Values are copied from the source documents named with them; the platform does not estimate values. '
        'A value applies from its value date; "as recorded on" shows what the platform knew on that date.')

def _date(s, name):
    if s in (None, ''): return None
    try: return dt.date.fromisoformat(str(s)[:10]).isoformat()
    except ValueError: raise HTTPException(422, f'{name} must be YYYY-MM-DD')

class ValueIn(BaseModel):
    feature_id: str = Field(pattern=r'^P-(NY|KS|KT)-\w+-\d+$')
    value_type: str = Field(pattern='^(market|rating|compensation|land_value_index)$')
    amount_kes: float = Field(gt=0, lt=1e13)
    basis: str = Field(pattern='^(whole_parcel|per_m2|per_hectare|per_acre)$')
    valuation_date: str
    method: str = Field(pattern='^(comparable_sales|income|cost|residual|mass_valuation|index)$')
    source_ref: str = Field(min_length=3, max_length=200)
    valuer: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)
    test: bool = False

class PriceIn(BaseModel):
    feature_id: str = Field(pattern=r'^P-(NY|KS|KT)-\w+-\d+$')
    transaction_type: str = Field(pattern='^(sale|lease_premium|compensation_award)$')
    price_kes: float = Field(gt=0, lt=1e13)
    transaction_date: str
    source_ref: str = Field(min_length=3, max_length=200)
    note: str | None = Field(default=None, max_length=500)
    test: bool = False

class WithdrawIn(BaseModel):
    note: str = Field(min_length=3, max_length=500)

def install(app, pool, Tx, current_user, need, audit, User):
    def parcel(c, fid):
        m = PARCEL_RE.match(fid)
        if not m: raise HTTPException(422, 'not a parcel id')
        town = CODET[m.group(1)]
        r = c.execute("""SELECT f.feature_id, f.town, (SELECT ST_Area(ST_Transform(v.g, %s)) FROM cadastre.la_spatialunit_version v WHERE v.town=%s AND v.block=%s AND v.parcel_no=%s
                           AND v.kind <> 'proposed' AND upper_inf(v.recorded_time) ORDER BY upper_inf(v.valid_time) DESC, lower(v.valid_time) DESC LIMIT 1) area
                         FROM gaz.feature f WHERE f.feature_id = %s AND f.class = 'parcel'""", [UTM[town], town, m.group(2), int(m.group(3)), fid]).fetchone()
        if not r: raise HTTPException(404, 'parcel not found')
        return r

    def per_m2(amount, basis, area):
        f = PER_M2[basis]
        if f is None: return round(float(amount) / float(area), 2) if area else None
        return round(float(amount) / f, 2)

    @app.get('/api/parcels/{fid}/values')
    def parcel_values(fid: str, on: str | None = None, known: str | None = None, u=Depends(need('citizen'))):
        on = _date(on, 'on') or dt.date.today().isoformat(); known = _date(known, 'known')
        staff = RANK[u.role] >= RANK['registrar']
        with Tx(u) as c:
            p = parcel(c, fid)
            # as recorded on a date: a record counts if it had been recorded by the end of that day and not yet withdrawn then
            kn = "recorded_time @> (%(k)s::date + 1)::timestamptz - interval '1 microsecond'" if known else 'upper_inf(recorded_time)'
            vals = c.execute(f"""SELECT valuation_id, value_type, amount_kes, basis, valuation_date, method, source_ref, valuer, status, note,
                                   lower(recorded_time) AS recorded_from, upper(recorded_time) AS recorded_to
                                 FROM ladm.vm_valuation WHERE feature_id = %(f)s AND status <> 'test' AND {kn} ORDER BY valuation_date DESC, valuation_id DESC""",
                             dict(f=fid, k=known)).fetchall()
            prices = c.execute(f"""SELECT price_id, transaction_type, price_kes, transaction_date, source_ref, note FROM ladm.vm_transactionprice
                                   WHERE feature_id = %(f)s AND status <> 'test' AND {kn} ORDER BY transaction_date DESC""", dict(f=fid, k=known)).fetchall()
        for v in vals: v['per_m2_kes'] = per_m2(v['amount_kes'], v['basis'], p['area'])
        # the value in force on a date is the latest of each type whose value date is not after it
        in_force = {}
        for v in sorted(vals, key=lambda x: (x['valuation_date'], x['valuation_id'])):
            if v['valuation_date'].isoformat() <= on: in_force[v['value_type']] = v['valuation_id']
        out = dict(feature_id=fid, on=on, known=known, parcel_area_m2=round(p['area'], 1) if p['area'] else None, valuations=vals,
                   in_force=in_force, transaction_prices=prices if staff else None, transaction_count=len(prices), note=NOTE)
        if not staff: out['price_note'] = 'Transaction prices are shown to registrars and administrators.'
        return out

    @app.post('/api/values', status_code=201)
    def value_create(b: ValueIn, u=Depends(need('registrar'))):
        vd = _date(b.valuation_date, 'valuation_date')
        if vd > dt.date.today().isoformat(): raise HTTPException(422, 'the value date cannot be in the future')
        with Tx(u) as c:
            p = parcel(c, b.feature_id)
            vid = c.execute("""INSERT INTO ladm.vm_valuation(feature_id, town, value_type, amount_kes, basis, valuation_date, method, source_ref, valuer, recorded_by, status, note)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING valuation_id""",
                            [b.feature_id, p['town'], b.value_type, b.amount_kes, b.basis, vd, b.method, b.source_ref, b.valuer, u.user_id, 'test' if b.test else 'recorded', b.note]).fetchone()['valuation_id']
            audit(c, u, 'value.record', 'vm_valuation', str(vid), dict(feature_id=b.feature_id, value_type=b.value_type, valuation_date=vd, source_ref=b.source_ref))
        return dict(valuation_id=vid, per_m2_kes=per_m2(b.amount_kes, b.basis, p['area']))

    @app.post('/api/values/{vid}/withdraw')
    def value_withdraw(vid: int, b: WithdrawIn, u=Depends(need('registrar'))):
        with Tx(u) as c:
            r = c.execute("UPDATE ladm.vm_valuation SET status='withdrawn', recorded_time=tstzrange(lower(recorded_time), now()), note=concat_ws(' · ', note, %s::text) "
                          "WHERE valuation_id=%s AND upper_inf(recorded_time) RETURNING feature_id", [b.note, vid]).fetchone()
            if not r: raise HTTPException(404, 'no current value with that id')
            audit(c, u, 'value.withdraw', 'vm_valuation', str(vid), dict(note=b.note))
        return dict(valuation_id=vid, status='withdrawn', history_kept=True)

    @app.post('/api/prices', status_code=201)
    def price_create(b: PriceIn, u=Depends(need('registrar'))):
        td = _date(b.transaction_date, 'transaction_date')
        if td > dt.date.today().isoformat(): raise HTTPException(422, 'the transaction date cannot be in the future')
        with Tx(u) as c:
            p = parcel(c, b.feature_id)
            pid = c.execute("""INSERT INTO ladm.vm_transactionprice(feature_id, town, transaction_type, price_kes, transaction_date, source_ref, recorded_by, status, note)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING price_id""",
                            [b.feature_id, p['town'], b.transaction_type, b.price_kes, td, b.source_ref, u.user_id, 'test' if b.test else 'recorded', b.note]).fetchone()['price_id']
            audit(c, u, 'price.record', 'vm_transactionprice', str(pid), dict(feature_id=b.feature_id, transaction_type=b.transaction_type, transaction_date=td))
        return dict(price_id=pid)

    @app.post('/api/prices/{pid}/withdraw')
    def price_withdraw(pid: int, b: WithdrawIn, u=Depends(need('registrar'))):
        with Tx(u) as c:
            r = c.execute("UPDATE ladm.vm_transactionprice SET status='withdrawn', recorded_time=tstzrange(lower(recorded_time), now()), note=concat_ws(' · ', note, %s::text) "
                          "WHERE price_id=%s AND upper_inf(recorded_time) RETURNING price_id", [b.note, pid]).fetchone()
            if not r: raise HTTPException(404, 'no current price with that id')
            audit(c, u, 'price.withdraw', 'vm_transactionprice', str(pid), dict(note=b.note))
        return dict(price_id=pid, status='withdrawn', history_kept=True)

    @app.get('/api/values/statistics')
    def sales_statistics(town: str = Query(pattern='^(Nyeri|Kisii|Kitale)$'), since: str | None = None, until: str | None = None, u=Depends(need('registrar'))):
        """Sales statistics after ISO 19152-4: recorded sales per registration block, with the median price per square metre."""
        since = _date(since, 'since') or '1900-01-01'; until = _date(until, 'until') or dt.date.today().isoformat()
        with Tx(u) as c:
            rows = c.execute("""SELECT split_part(t.feature_id, '-', 3) AS block, t.price_kes,
                                  (SELECT ST_Area(ST_Transform(v.g, %(utm)s)) FROM cadastre.la_spatialunit_version v WHERE v.town = t.town
                                     AND v.block = split_part(t.feature_id, '-', 3) AND v.parcel_no = split_part(t.feature_id, '-', 4)::int AND v.kind <> 'proposed'
                                     AND v.valid_time @> t.transaction_date AND upper_inf(v.recorded_time) LIMIT 1) AS area
                                FROM ladm.vm_transactionprice t WHERE t.town = %(t)s AND t.transaction_type = 'sale' AND t.status = 'recorded' AND upper_inf(t.recorded_time)
                                  AND t.transaction_date BETWEEN %(a)s AND %(b)s""", dict(t=town, a=since, b=until, utm=UTM[town])).fetchall()
        blocks = {}
        for r in rows: blocks.setdefault(r['block'], []).append(r)
        out = []
        for blk, rs in sorted(blocks.items()):
            pm = [float(r['price_kes']) / float(r['area']) for r in rs if r['area']]
            out.append(dict(block=blk, sales=len(rs), median_price_kes=round(median(float(r['price_kes']) for r in rs), 0),
                            median_per_m2_kes=round(median(pm), 2) if pm else None))
        return dict(town=town, since=since, until=until, blocks=out, sales=len(rows),
                    note='Computed only from sales recorded on the platform. Areas are those of the parcel version in force on the sale date. Few sales make a median unreliable.')
