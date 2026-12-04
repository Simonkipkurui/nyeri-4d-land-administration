"""Shared text normalisation and parsing for the gazetteer (also mirrored in SQL as gaz.norm)."""
import re, unicodedata
ROMAN = {'i': 1, 'ii': 2, 'iii': 3, 'iv': 4, 'v': 5, 'vi': 6, 'vii': 7, 'viii': 8, 'ix': 9, 'x': 10}
ABBR = [(r'\bblk\b\.?', 'block'), (r'\bbl\b\.?', 'block'), (r'\bmun\b\.?', 'municipality'), (r'\bmunic\b\.?', 'municipality'),
        (r'\bmuni\b\.?', 'municipality'), (r'\bpcl\b\.?', 'parcel'), (r'\bplot\b', 'parcel'), (r'\bno\b\.?', ''), (r'\bst\b\.?', 'street'), (r'\bmt\b\.?', 'mount')]
def norm(s):
    if s is None: return ''
    s = unicodedata.normalize('NFKD', str(s)).encode('ascii', 'ignore').decode().lower()
    s = s.replace("'", '').replace('’', '')
    for a, b in ABBR: s = re.sub(a, b, s)
    s = re.sub(r'[^a-z0-9/ ]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()
def title(s):
    s = str(s).strip().title()
    return re.sub(r"'([A-Za-z])", lambda m: "'" + m.group(1).lower(), s)

# ---------- register cell parsers ----------
DATE_PATS = [
    (re.compile(r'^(\d{4})-(\d{1,2})-(\d{1,2})$'), 'ymd'),
    (re.compile(r'^([\d?]{1,2})[./-]([\d?]{1,2})[./-]([\d?]{2,4})$'), 'dmy'),
]
MONTHS = {m: i for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], 1)}
def parse_date(s):
    """Return (iso_date or None, precision, raw). Unknown day -> 15th, unknown month -> 1 July (as in Objective Two)."""
    if s is None: return None, None, s
    mm = re.search(r'(\d{1,2})\s+([A-Za-z]{3,9})\.?\s+(\d{4})', str(s))
    if mm and mm.group(2)[:3].lower() in MONTHS: return f'{int(mm.group(3))}-{MONTHS[mm.group(2)[:3].lower()]:02d}-{int(mm.group(1)):02d}', 'day', s
    t = str(s).strip().replace(' ', '')
    m = re.search(r'(\d{1,2}|\?{1,2}|\d\?|\?\d)[./-](\d{1,2}|\?{1,2}|\d\?|\?\d)[./-](\d{4}|\d{2})', t)
    if re.match(r'^\d{4}-\d{2}-\d{2}$', t): return t, 'day', s
    if not m: 
        y = re.search(r'(19|20)\d{2}', t)
        return (f'{y.group(0)}-07-01', 'year', s) if y else (None, None, s)
    d, mo, y = m.groups()
    y = int(y) if len(y) == 4 else (2000 + int(y) if int(y) < 30 else 1900 + int(y))
    if '?' in mo or not mo.isdigit() or not 1 <= int(mo) <= 12: return f'{y}-07-01', 'year', s
    if '?' in d or not d.isdigit() or not 1 <= int(d) <= 31: return f'{y}-{int(mo):02d}-15', 'month', s
    return f'{y}-{int(mo):02d}-{int(d):02d}', 'day', s

def parse_parcels(s):
    """'303 & 375' -> [303, 375]; '323-329' -> 323..329; '1031-32' -> 1031, 1032; uncertain digits flagged."""
    out, unc = [], False
    if s is None: return out, unc
    t = re.sub(r'\([^)]*\)', ' ', str(s)).strip()
    if t in ('', 'nan', 'None'): return out, unc
    for part in re.split(r'\s*(?:&|,|;|\band\b|\+)\s*', t):
        part = part.strip()
        if not part: continue
        if '?' in part: unc = True; continue
        m = re.match(r'^(\d+)\s*[-–]\s*(\d+)$', part)
        if m:
            a, b = m.groups(); ai = int(a)
            bi = int(b) if len(b) >= len(a) else int(a[:len(a) - len(b)] + b)
            if bi >= ai and bi - ai <= 400: out += list(range(ai, bi + 1)); continue
            unc = True; continue
        m = re.match(r'^(\d+)$', part)
        if m: out.append(int(m.group(1))); continue
        unc = True
    return out, unc

DOC_PATS = [
    ('mutation', re.compile(r'\bmut(?:ation)?\s*/\s*([a-z]{2,4})\s*/\s*([\d/]+)', re.I)),
    ('ct_file', re.compile(r'\bct\s*/?\s*(\d+)\s*/?\s*(?:vol\.?\s*)?([\d/]+)', re.I)),
    ('filed_record', re.compile(r'\bf\s*/\s*r\s*\.?\s*([\d/–-]+)', re.I)),
]
def parse_doc(s):
    if s is None: return []
    t = str(s); out = []
    for kind, p in DOC_PATS:
        for m in p.finditer(t): out.append((kind, m.group(0).strip()))
    d = re.search(r'\bof\s+(\d{1,2}\s+[A-Za-z]{3,9}\.?\s+\d{4}|[\d?./-]+)', t)
    return out, (parse_date(d.group(1))[:2] if d else (None, None))
