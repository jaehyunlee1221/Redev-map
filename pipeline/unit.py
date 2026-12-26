"""빌라 매물의 실제 대지지분·공시가격 (집 PC에서 listings.py가 부름. 브이월드는 국내 IP만 받음)
  네이버에는 대지지분이 거의 없음 → 매물 위치가 들어간 필지(data/seed 연속지적도)의 지번으로 브이월드에서
  ① 공동주택가격(getApartHousingPriceAttr): 호마다 전용면적·층·공시가격  ② 대지권등록부(ldaregList): 호마다 대지권 비율
  → 매물의 전용면적·층이 맞는 호의 값. 네이버는 호수를 안 알려 줘서 여러 호가 걸리면, 지분이 서로 비슷할 때만(±10%) 중간값
  위치 정확도: 이름에 지번이 적힌 매물 875건 중 88%가 그 필지 안, 99%가 20m 안 (2026-12-24) → 안 맞으면 가까운 필지 3곳까지 더 봄
  받은 값은 이 PC의 data/listing_units.json.gz에만 저장 (어느 지번에 매물이 있는지 드러나므로 저장소에 올리지 않음)"""
import gzip, json, re, threading, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from statistics import median
from .common import ROOT, SEED
from .gongsi import API as GONGSI, floor, num

LDA = 'https://api.vworld.kr/ned/data/ldaregList'
CACHE, DAYS, EMPTY, VER = ROOT / 'data' / 'listing_units.json.gz', 200, 30, 2  # VER이 다른 저장값은 다시 받음 (1은 대지지분을 못 읽던 때)


def share(v):
    """대지권 비율 '25.31/180.5' 또는 '180.5분의 25.31' → 지분 ㎡ (분자). 아니면 None"""
    s = str(v or '').replace(',', '')
    n = [float(x) for x in re.findall(r'\d+(?:\.\d+)?', s)]
    if len(n) != 2: return None
    a, b = (n[1], n[0]) if '분의' in s else n
    return a if 0 < a <= b else None


def ho(v):
    return re.sub(r'\D', '', str(v or '')).lstrip('0')


def units(price, lda):
    """공동주택가격 행 + 대지권등록부 행 → [[전용㎡, 층, 공시가격 만원, 연도, 대지지분㎡|None]]. 동 이름은 두 자료의 표기가 달라 같은 호가 하나뿐일 때는 안 봄"""
    L = {}
    for r in lda:
        q = next((share(v) for k, v in r.items() if 'qota' in k.lower() and share(v)), None)
        if q and ho(r.get('buldHoNm')): L.setdefault(ho(r['buldHoNm']), {})[ho(r.get('buldDongNm')) or str(r.get('buldDongNm') or '')] = q
    P = {}
    for r in price:
        k, y = (r.get('dongNm'), r.get('hoNm')), int(num(r.get('stdrYear')))
        if num(r.get('prvuseAr')) and y >= P.get(k, (0,))[0]: P[k] = (y, r)
    out = []
    for (d, h), (y, r) in P.items():
        c = L.get(ho(h)) or {}
        q = c.get(ho(d) or str(d or '')) or (next(iter(c.values())) if len(set(c.values())) == 1 else None)
        out.append([num(r['prvuseAr']), floor(r.get('floorNm')) or int(ho(h)[:-2] or 0), round(num(r.get('pblntfPc')) / 1e4), y, q])
    return out


def pick(U, area, fl):
    """매물 전용면적(±0.6㎡)·층('3/5', '고/5')에 맞는 호 → (대지지분, 공시가격 만원, 연도). 없으면 None"""
    c = [u for u in U if abs(u[0] - area) <= .6]
    if not c: return None
    a, b = (str(fl or '').split('/') + [''])[:2]
    top = int(num(re.sub(r'\D', '', b))) or max(u[1] for u in U)
    if a in ('저', '중', '고') and a: f = [u for u in c if (u[1] <= top / 3) == (a == '저') and (u[1] > top * 2 / 3) == (a == '고')]
    else: f = [u for u in c if u[1] == floor(a)] if a else []
    c = f or c
    q, p = [u[4] for u in c if u[4]], [u for u in c if u[2]]
    land = median(q) if q and max(q) - min(q) <= .1 * median(q) else None
    if land and not .1 * area <= land <= 3 * area: land = None  # 분자가 ㎡가 아닌 등록(예: 1/8)이면 버림
    return (round(land, 2) if land else None, round(median(u[2] for u in p)) if p else None, max(u[3] for u in p) if p else None)


def doubt(r, ks, have):
    """공동주택 공시가격으로 본 의심: 32 = 건물에서 주택이 시작되는 층보다 아래 층 (근생·오피스텔은 공동주택 공시가격이 없음), 64 = 지은 지 2년 넘었는데 그 자리에 공시가격 자체가 없음 (지번이 어긋난 경우도 있음), 0 = 괜찮거나 모름
    설명에 '근생'이라고 적힌 매물 44건 중 19건이 32, 안 적힌 매물은 10,225건 중 75건 (2026-12-25). 1층부터 근생인 옛 건물의 반지하 집은 뺌"""
    if not ks or any(k not in have for k in ks): return 0
    F, A = have[ks[0]]['u'], [u for k in ks for u in have[k]['u']]
    y = int(num(str(r.get('built') or '')[:4]))
    if not A: return 64 if 1950 < y <= time.localtime().tm_year - 2 else 0
    a = str(r.get('floor') or '').split('/')[0]
    if not F or not re.fullmatch(r'B?\d+', a): return 0
    f = floor(a)
    if f < 0 and y < 2005: return 0
    return 32 if f < min(u[1] for u in F) and not any(u[1] == f for u in A) else 0


def nosize(r, ks, have):
    """256 = 그 건물(과 둘레 필지)의 공동주택 공시가격에 이 전용면적(±2㎡)의 집이 없음: 면적을 잘못 적었거나, 통매매·쪼갠 방·다른 건물. 매물 10,714건 중 299건 (2026-12-26)"""
    if not ks or any(k not in have for k in ks) or not have[ks[0]]['u'] or not r.get('area'): return 0
    return 0 if any(abs(u[0] - r['area']) <= 2 for k in ks for u in have[k]['u']) else 256


def parcels(V, near=1.5e-4):
    """매물들 → {매물 번호: [지번(PNU) …]} 위치가 들어간 필지 먼저, 그다음 약 15m 안 가까운 순 3곳"""
    from shapely import STRtree, points
    from shapely.geometry import shape
    by, out = {}, {}
    for r in V: by.setdefault(str(r['dong_code']), []).append(r)
    for d, L in by.items():
        f = SEED / d[:5] / f'{d}_parcels.json.gz'
        if not f.exists(): continue
        F = json.loads(gzip.open(f).read())
        G, N = [shape(p['geometry']) for p in F], [p['properties']['pnu'] for p in F]
        t = STRtree(G)
        for r in L:
            pt = points(r['lng'], r['lat'])
            out[str(r['article_no'])] = [N[i] for _, i in sorted((G[i].distance(pt), i) for i in t.query(pt, predicate='dwithin', distance=near))][:4]
    return out


def homes(V):
    """매물들 → {매물 번호: 필지 경계}. 이름에 적힌 지번이 100m 안에 있으면 그 필지, 아니면 위치가 들어간 필지 (구역 안팎을 필지로 가르는 데 씀)"""
    from shapely import STRtree, points
    from shapely.geometry import shape
    by, out = {}, {}
    for r in V: by.setdefault(str(r['dong_code']), []).append(r)
    for d, L in by.items():
        f = SEED / d[:5] / f'{d}_parcels.json.gz'
        if not f.exists(): continue
        F = json.loads(gzip.open(f).read())
        G = [shape(p['geometry']) for p in F]; N = {p['properties']['pnu']: i for i, p in enumerate(F)}; t = STRtree(G)
        for r in L:
            pt = points(r['lng'], r['lat']); m = re.search(r'\((\d{1,4})(?:-(\d{1,4}))?[,)]', str(r['name'] or ''))
            i = N.get(f'{d}1{int(m[1]):04d}{int(m[2] or 0):04d}') if m else None
            if i is None or G[i].distance(pt) > .001: i = next(iter(t.query(pt, predicate='within')), None)
            if i is not None: out[str(r['article_no'])] = G[i]
    return out


def enrich(V, minutes=40):
    """→ {매물 번호: (대지지분, 공시가격, 연도, 의심(doubt))}. 못 받은 지번은 다음 실행에 이어서"""
    from .fetch import get, ned, Stop
    have = {k: v for k, v in (json.loads(gzip.open(CACHE).read()) if CACHE.exists() else {}).items() if v.get('v') == VER or not v['u']}
    where, now, until, st, err, stop, lock = parcels(V), time.time(), time.time() + minutes * 60, Counter(), Counter(), [], threading.Lock()
    fresh = lambda k: k in have and now - have[k]['d'] < (DAYS if have[k]['u'] else EMPTY) * 86400
    y = time.localtime().tm_year

    def load(k):
        if fresh(k): return have[k]['u']
        if stop or time.time() > until: return None
        price = ned(k, GONGSI, stdrYear=y) or ned(k, GONGSI, stdrYear=y - 1)
        lda = ned(k, LDA) if price else []
        u = units(price, lda)
        with lock:
            have[k] = dict(d=int(time.time()), u=u, v=VER); st['지번'] += 1; st['공시가격 있음'] += bool(u); st['대지권 있음'] += any(x[4] for x in u)
            if lda and st['예시'] < 2: st['예시'] += 1; print('  대지권 예시', {a: b for a, b in lda[0].items() if a.startswith(('buld', 'lda'))}, '→', u[:1], flush=True)
        return u

    def one(r):
        n = str(r['article_no'])
        for k in where.get(n, []):
            try: u = load(k)
            except Stop as e: stop.append(str(e)); return
            except Exception as e:
                with lock:
                    err[re.sub(r'key=[^&\s]+', 'key=…', str(e))[:120]] += 1
                    if sum(err.values()) >= 20 and not st['지번']: stop.append('계속 실패')
                return
            if u is None: return
            p = pick(u, r['area'], r['floor'])
            if p: return n, p
    with ThreadPoolExecutor(4) as ex: out = dict(x for x in ex.map(one, V) if x)
    for r in V:
        n = str(r['article_no']); d = doubt(r, where.get(n, []), have) | nosize(r, where.get(n, []), have)
        if n in out or d: out[n] = (*out.get(n, (None, None, None)), d)
    CACHE.parent.mkdir(exist_ok=True)
    with gzip.open(CACHE, 'wt', encoding='utf-8') as f: json.dump(have, f, separators=(',', ':'))
    print(f"빌라 상세: 매물 {len(V)}건 중 공시가격 {sum(bool(p[1]) for p in out.values())}건 · 실제 대지지분 {sum(bool(p[0]) for p in out.values())}건 · 새로 받은 것 {dict(st)} · 실패 {sum(err.values())} {err.most_common(1)} {stop[:1]}", flush=True)
    return out
