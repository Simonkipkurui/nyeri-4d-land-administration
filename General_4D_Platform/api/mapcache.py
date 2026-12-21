"""Map image cache and rendering limits for MapServer.

Every GetMap request starts a MapServer process. On a small instance many parallel processes make every request slow
and can exhaust memory, so rendering is limited to a few processes at a time and finished images are kept on disk.
The web client asks for fixed 512 px tiles, so the same tile is requested again and again and is rendered only once.

Static layers (imagery, land cover, wards, blocks, places, RTK points) are cached until the cache is cleared.
Time-dependent layers (parcels, changes, proposed) are keyed by their date parameters and by the data version
(the latest map-changing entry in the audit log), so a recorded decision shows on the map at once.
"""
import os, hashlib, threading, time, math, urllib.parse as up
from fastapi import Response

LIMIT = threading.BoundedSemaphore(int(os.environ.get('O3_MS_CONCURRENCY', '2')))
CACHE = os.environ.get('O3_TILE_CACHE', '/tmp/o3-tiles')
MAX_FILES = int(os.environ.get('O3_TILE_CACHE_FILES', '20000'))
TTL = int(os.environ.get('O3_DYNAMIC_TTL', '30'))
DYNAMIC = {'parcels', 'changes', 'proposed'}
SKIP = {'r', '_', '_t0'}            # cache-busting parameters that do not change the picture
_count = [None]


def limited(render):
    """Wrap the MapServer runner so that at most LIMIT processes render at once (requests queue instead of failing)."""
    def run(*a, **k):
        with LIMIT:
            return render(*a, **k)
    return run


def _norm(k, v):
    k = k.upper()
    if k == 'BBOX':
        try: v = ','.join('%.1f' % float(x) for x in v.split(','))
        except ValueError: pass
    elif k in ('TRANSPARENT', 'FORMAT', 'SERVICE', 'REQUEST', 'CRS', 'SRS'): v = v.lower()
    return k, v


def _key(params):
    items = sorted(_norm(k, v) for k, v in params if k.lower() not in SKIP)
    return hashlib.sha1(up.urlencode(items).encode()).hexdigest()


def _trim():
    if _count[0] is None:
        _count[0] = sum(len(f) for _, _, f in os.walk(CACHE))
    if _count[0] <= MAX_FILES: return
    files = sorted((os.path.getatime(os.path.join(d, n)), os.path.join(d, n)) for d, _, fs in os.walk(CACHE) for n in fs)
    for _, p in files[: len(files) // 5]:
        try: os.remove(p)
        except OSError: pass
    _count[0] = None


def serve(params, render, version=None):
    """params: list of (name, value) from the request; render(): Response from MapServer; version(): data version."""
    p = {k.upper(): v for k, v in params}
    req = p.get('REQUEST', '').lower()
    if req not in ('getmap', 'getlegendgraphic'):
        return render()
    layers = set(filter(None, (p.get('LAYERS') or p.get('LAYER') or '').split(',')))
    dynamic = bool(layers & DYNAMIC)
    if dynamic:
        v = None
        try: v = version() if version else None
        except Exception: v = None
        extra = [('_VERSION', str(v))] if v is not None else [('_BUCKET', str(int(time.time() // TTL)))]
    else:
        extra = []
    key = _key(list(params) + extra)
    folder = os.path.join(CACHE, key[:2])
    cache_hdr = 'private, max-age=%d' % (TTL if dynamic else 7 * 86400)
    for ext, ct in (('png', 'image/png'), ('jpg', 'image/jpeg')):
        f = os.path.join(folder, key + '.' + ext)
        if os.path.exists(f):
            with open(f, 'rb') as fh:
                return Response(fh.read(), media_type=ct, headers={'Cache-Control': cache_hdr, 'X-Tile-Cache': 'hit'})
    resp = render()
    ct = resp.media_type or ''
    if resp.status_code == 200 and ct in ('image/png', 'image/jpeg') and len(resp.body) > 0:
        os.makedirs(folder, exist_ok=True)
        tmp = os.path.join(folder, key + '.tmp%d' % threading.get_ident())
        with open(tmp, 'wb') as fh: fh.write(resp.body)
        os.replace(tmp, os.path.join(folder, key + ('.jpg' if ct == 'image/jpeg' else '.png')))
        _count[0] = (_count[0] or 0) + 1
        _trim()
        resp.headers['Cache-Control'] = cache_hdr
        resp.headers['X-Tile-Cache'] = 'miss'
    return resp


# ---------------- warm-up: render the opening views of each town in the background ----------------
R = 6378137.0
ORIGIN = math.pi * R


def tiles_for(bbox3857, z, size=512):
    """XYZ tiles (tileSize 512, as the web client uses) that cover a box in EPSG:3857."""
    res = 2 * ORIGIN / (size * 2 ** z) * size          # tile width in metres
    x0, y0, x1, y1 = bbox3857
    for tx in range(int((x0 + ORIGIN) // res), int((x1 + ORIGIN) // res) + 1):
        for ty in range(int((ORIGIN - y1) // res), int((ORIGIN - y0) // res) + 1):
            yield (-ORIGIN + tx * res, ORIGIN - (ty + 1) * res, -ORIGIN + (tx + 1) * res, ORIGIN - ty * res)


def warm(towns, render_qs, zooms=(13, 12, 14, 15), delay=3):
    """towns: {name: (wide_box, core_box, [(layers, format, extra_params)])} in EPSG:3857; the wide box is used up to zoom 13."""
    os.makedirs(CACHE, exist_ok=True)
    try: os.close(os.open(os.path.join(CACHE, '.warm.lock'), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError: return          # another worker process is already doing it

    def job():
        time.sleep(delay)
        done = 0
        for z in zooms:                                   # opening zoom levels of every town first
            for name, (wide, core, layers) in towns.items():
                for tb in tiles_for(wide if z <= 13 else core, z):
                    for lay, fmt, extra in layers:
                        q = [('SERVICE', 'WMS'), ('VERSION', '1.3.0'), ('REQUEST', 'GetMap'), ('FORMAT', fmt),
                             ('TRANSPARENT', 'true' if fmt == 'image/png' else 'false'), ('LAYERS', lay), ('STYLES', ''),
                             ('WIDTH', '512'), ('HEIGHT', '512'), ('CRS', 'EPSG:3857'), ('BBOX', ','.join('%.6f' % v for v in tb))] + list(extra)
                        try: render_qs(q); done += 1; time.sleep(0.08)
                        except Exception: pass
        print('[tiles] warm-up finished:', done, 'tiles', flush=True)
    threading.Thread(target=job, daemon=True, name='tile-warmup').start()
