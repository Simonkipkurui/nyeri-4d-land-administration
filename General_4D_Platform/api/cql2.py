"""CQL2 (OGC 21-065) filters for OGC API - Features - Part 3, translated to parameterised PostGIS SQL.

Supported (text and JSON encodings): comparison (= <> < <= > >=), LIKE, BETWEEN, IN, IS NULL, AND / OR / NOT, parentheses,
S_INTERSECTS / S_WITHIN / S_CONTAINS / S_DISJOINT with WKT or BBOX(...) literals, and T_INTERSECTS / T_DURING / T_BEFORE / T_AFTER
on interval queryables with DATE('...') or INTERVAL('...','...') literals. Only declared queryables can be used, so a filter can never
reach a column or function that is not on the list."""
import re

class CQLError(ValueError): pass

TOKEN = re.compile(r"""\s*(?:(?P<str>'(?:[^']|'')*')|(?P<num>-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)|(?P<op><=|>=|<>|=|<|>)|(?P<p>[(),])|(?P<qid>"[^"]+")|(?P<id>[A-Za-z_][\w:.]*))""")
GEOMS = ('POINT', 'LINESTRING', 'POLYGON', 'MULTIPOINT', 'MULTILINESTRING', 'MULTIPOLYGON')
SPATIAL = {'S_INTERSECTS': 'ST_Intersects', 'S_WITHIN': 'ST_Within', 'S_CONTAINS': 'ST_Contains', 'S_DISJOINT': 'ST_Disjoint'}
TEMPORAL = ('T_INTERSECTS', 'T_DURING', 'T_BEFORE', 'T_AFTER')
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}(T[\d:.]+Z?)?$')

def _tokens(s):
    out, i = [], 0
    while i < len(s):
        if s[i:].strip() == '': break
        m = TOKEN.match(s, i)
        if not m or m.end() == i: raise CQLError(f'cannot read the filter at position {i}: {s[i:i + 20]!r}')
        kind = m.lastgroup; val = m.group(kind)
        if kind == 'str': val = val[1:-1].replace("''", "'")
        if kind == 'qid': kind, val = 'id', val[1:-1]
        out.append((kind, val)); i = m.end()
    return out

class _Parser:
    """queryables: {name: (sql_expression, type)} with type in string, number, date, boolean, geometry, interval (interval: (lower_sql, upper_sql))."""
    def __init__(self, tokens, queryables, text):
        self.t, self.i, self.q, self.args, self.text = tokens, 0, {k.lower(): (k, v) for k, v in queryables.items()}, {}, text
    def peek(self, k=0): return self.t[self.i + k] if self.i + k < len(self.t) else (None, None)
    def kw(self, *words):
        k, v = self.peek()
        return k == 'id' and v.upper() in words
    def take(self, kind=None, val=None):
        k, v = self.peek()
        if k is None: raise CQLError('the filter ends too early')
        if (kind and k != kind) or (val and str(v).upper() != val): raise CQLError(f'expected {val or kind}, found {v!r}')
        self.i += 1; return v
    def param(self, v):
        n = f'cql{len(self.args)}'; self.args[n] = v; return f'%({n})s'

    def parse(self):
        sql = self.expr()
        if self.i != len(self.t): raise CQLError(f'unexpected {self.peek()[1]!r}')
        return sql
    def expr(self):
        parts = [self.conj()]
        while self.kw('OR'): self.take(); parts.append(self.conj())
        return parts[0] if len(parts) == 1 else '(' + ' OR '.join(parts) + ')'
    def conj(self):
        parts = [self.neg()]
        while self.kw('AND'): self.take(); parts.append(self.neg())
        return parts[0] if len(parts) == 1 else '(' + ' AND '.join(parts) + ')'
    def neg(self):
        if self.kw('NOT'): self.take(); return f'(NOT {self.neg()})'
        return self.pred()
    def pred(self):
        k, v = self.peek()
        if k == 'p' and v == '(':
            self.take(); s = self.expr(); self.take('p', ')'); return f'({s})'
        if k == 'id' and v.upper() in SPATIAL: return self.spatial()
        if k == 'id' and v.upper() in TEMPORAL: return self.temporal()
        left, lt = self.scalar()
        neg = False
        if self.kw('NOT'): self.take(); neg = True
        if self.kw('LIKE'):
            self.take(); r, _ = self.scalar(); return f"({left}::text {'NOT ' if neg else ''}LIKE {r})"
        if self.kw('BETWEEN'):
            self.take(); a, _ = self.scalar(); self.take('id', 'AND'); b, _ = self.scalar()
            return f"({left} {'NOT ' if neg else ''}BETWEEN {a} AND {b})"
        if self.kw('IN'):
            self.take(); self.take('p', '('); items = [self.scalar()[0]]
            while self.peek() == ('p', ','): self.take(); items.append(self.scalar()[0])
            self.take('p', ')'); return f"({left} {'NOT ' if neg else ''}IN ({', '.join(items)}))"
        if self.kw('IS'):
            self.take(); n = False
            if self.kw('NOT'): self.take(); n = True
            self.take('id', 'NULL'); return f"({left} IS {'NOT ' if n else ''}NULL)"
        if neg: raise CQLError('NOT must come before LIKE, BETWEEN or IN here')
        op = self.take('op'); right, rt = self.scalar()
        return f'({left} {op} {right})'
    def scalar(self):
        k, v = self.peek()
        if k == 'str': self.take(); return self.param(v), 'string'
        if k == 'num': self.take(); return self.param(float(v) if any(c in v for c in '.eE') else int(v)), 'number'
        if k == 'id':
            u = v.upper()
            if u in ('TRUE', 'FALSE'): self.take(); return ('TRUE' if u == 'TRUE' else 'FALSE'), 'boolean'
            if u in ('DATE', 'TIMESTAMP'):
                self.take(); self.take('p', '('); d = self.take('str'); self.take('p', ')')
                if not DATE_RE.match(d): raise CQLError(f'not a date: {d!r}')
                return self.param(d[:10]) + '::date', 'date'
            if u in SPATIAL or u in TEMPORAL: raise CQLError(f'{v} cannot be compared')
            name = v.lower()
            if name not in self.q: raise CQLError(f'unknown queryable {v!r}; see the queryables of this collection')
            self.take(); expr, typ = self.q[name][1]
            if typ in ('geometry', 'interval'): raise CQLError(f'{v} can only be used in spatial or temporal functions')
            return expr, typ
        raise CQLError(f'expected a value, found {v!r}')
    def geom(self):
        k, v = self.peek()
        if k == 'id' and v.upper() == 'BBOX':
            self.take(); self.take('p', '('); n = [self.take('num')]
            while self.peek() == ('p', ','): self.take(); n.append(self.take('num'))
            self.take('p', ')')
            if len(n) != 4: raise CQLError('BBOX needs four numbers')
            return 'ST_MakeEnvelope(' + ', '.join(self.param(float(x)) for x in n) + ', 4326)'
        if k == 'id' and v.upper() in GEOMS:
            self.take(); depth = 0; raw = [v.upper()]
            while True:
                kk, vv = self.peek()
                if kk is None: raise CQLError('unclosed geometry')
                self.i += 1
                if vv == '(': depth += 1
                elif vv == ')': depth -= 1
                raw.append(vv if kk != 'p' or vv != ',' else ',')
                if depth == 0: break
            wkt = raw[0] + ''.join(x if x in '(),' else ' ' + x for x in raw[1:])
            if not re.fullmatch(r'[A-Z]+[\s\d.,()eE+-]+', wkt): raise CQLError('geometry literal not valid')
            return f'ST_GeomFromText({self.param(wkt)}, 4326)'
        if k == 'id' and v.lower() in self.q and self.q[v.lower()][1][1] == 'geometry':
            self.take(); return self.q[v.lower()][1][0]
        raise CQLError(f'expected a geometry, found {v!r}')
    def spatial(self):
        fn = SPATIAL[self.take().upper()]; self.take('p', '('); a = self.geom(); self.take('p', ','); b = self.geom(); self.take('p', ')')
        return f'{fn}({a}, {b})'
    def interval(self):
        """Returns (lower_sql, upper_sql) with NULL for an open end."""
        k, v = self.peek()
        if k == 'id' and v.upper() == 'INTERVAL':
            self.take(); self.take('p', '('); a = self.take('str'); self.take('p', ','); b = self.take('str'); self.take('p', ')')
            ends = []
            for d in (a, b):
                if d == '..': ends.append('NULL::date')
                elif DATE_RE.match(d): ends.append(self.param(d[:10]) + '::date')
                else: raise CQLError(f'not a date: {d!r}')
            return ends[0], ends[1] + ' + 1' if ends[1] != 'NULL::date' else ends[1]
        if k == 'id' and v.upper() in ('DATE', 'TIMESTAMP'):
            d, _ = self.scalar(); return d, f'({d} + 1)'
        if k == 'id' and v.lower() in self.q and self.q[v.lower()][1][1] == 'interval':
            self.take(); lo, hi = self.q[v.lower()][1][0]; return lo, hi
        if k == 'id' and v.lower() in self.q and self.q[v.lower()][1][1] == 'date':
            self.take(); e = self.q[v.lower()][1][0]; return e, f'({e} + 1)'
        raise CQLError(f'expected an interval or a date, found {v!r}')
    def temporal(self):
        fn = self.take().upper(); self.take('p', '('); a = self.interval(); self.take('p', ','); b = self.interval(); self.take('p', ')')
        ra, rb = f"daterange({a[0]}, {a[1]}, '[)')", f"daterange({b[0]}, {b[1]}, '[)')"
        return {'T_INTERSECTS': f'({ra} && {rb})', 'T_DURING': f'({ra} <@ {rb})', 'T_BEFORE': f'({ra} << {rb})', 'T_AFTER': f'({ra} >> {rb})'}[fn]

def _from_json(j):
    """CQL2-JSON to CQL2-text (same grammar), so both encodings share one translator."""
    if isinstance(j, bool): return 'TRUE' if j else 'FALSE'
    if isinstance(j, (int, float)): return repr(j)
    if isinstance(j, str): return "'" + j.replace("'", "''") + "'"
    if isinstance(j, dict):
        if 'property' in j: return '"' + j['property'].replace('"', '') + '"'
        if 'date' in j: return f"DATE('{j['date']}')"
        if 'timestamp' in j: return f"TIMESTAMP('{j['timestamp']}')"
        if 'interval' in j: return 'INTERVAL(' + ', '.join(f"'{x}'" for x in j['interval']) + ')'
        if 'bbox' in j: return 'BBOX(' + ', '.join(repr(float(x)) for x in j['bbox']) + ')'
        if 'type' in j and 'coordinates' in j:
            def ring(c): return '(' + ', '.join(' '.join(repr(float(x)) for x in p) for p in c) + ')'
            t, c = j['type'].upper(), j['coordinates']
            if t == 'POINT': return f"POINT({' '.join(repr(float(x)) for x in c)})"
            if t == 'POLYGON': return 'POLYGON(' + ', '.join(ring(r) for r in c) + ')'
            if t == 'MULTIPOLYGON': return 'MULTIPOLYGON(' + ', '.join('(' + ', '.join(ring(r) for r in p) + ')' for p in c) + ')'
            if t == 'LINESTRING': return 'LINESTRING' + ring(c)
            raise CQLError(f'geometry type {t} not supported')
        op, args = j.get('op', '').lower(), j.get('args', [])
        a = [_from_json(x) for x in args]
        if op in ('and', 'or'): return '(' + f' {op.upper()} '.join(a) + ')'
        if op == 'not': return f'NOT ({a[0]})'
        if op in ('=', '<>', '<', '<=', '>', '>='): return f'{a[0]} {op} {a[1]}'
        if op == 'like': return f'{a[0]} LIKE {a[1]}'
        if op == 'between': return f'{a[0]} BETWEEN {a[1]} AND {a[2]}'
        if op == 'in': return f"{a[0]} IN ({', '.join(_from_json(x) for x in args[1])})"
        if op == 'isnull': return f'{a[0]} IS NULL'
        if op.upper() in SPATIAL or op.upper() in TEMPORAL: return f'{op.upper()}({a[0]}, {a[1]})'
        raise CQLError(f'operator {op!r} not supported')
    raise CQLError('filter JSON not understood')

def to_sql(text, queryables, lang='cql2-text'):
    """Returns (sql, params). Raises CQLError with a readable message."""
    if lang == 'cql2-json':
        import json
        try: text = _from_json(json.loads(text) if isinstance(text, str) else text)
        except (ValueError, KeyError, IndexError, TypeError) as e: raise CQLError(f'filter JSON not understood: {e}')
    elif lang != 'cql2-text': raise CQLError('filter-lang must be cql2-text or cql2-json')
    if len(text) > 4000: raise CQLError('filter too long')
    p = _Parser(_tokens(text), queryables, text)
    return p.parse(), p.args

def queryables_doc(cid, title, queryables, base):
    """JSON Schema of the queryables (OGC API - Features - Part 3)."""
    T = {'string': {'type': 'string'}, 'number': {'type': 'number'}, 'boolean': {'type': 'boolean'}, 'date': {'type': 'string', 'format': 'date'},
         'geometry': {'$ref': 'https://geojson.org/schema/Geometry.json'}, 'interval': {'type': 'array', 'items': {'type': 'string', 'format': 'date'}, 'description': 'validity interval [start, end)'}}
    return {'$schema': 'https://json-schema.org/draft/2020-12/schema', '$id': f'{base}/oapi/collections/{cid}/queryables', 'type': 'object',
            'title': title, 'properties': {k: dict(T[v[1]], title=k) for k, v in queryables.items()}, 'additionalProperties': False}
