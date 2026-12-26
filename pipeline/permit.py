"""토지거래허가구역: 받아 둔 토지이용계획(전 필지)으로 구역마다 확인 → 구역 속성 pz = [안쪽 필지 중 묶인 비율, 바로 바깥 비율, 필지 수]
  서울·성남은 모든 필지에 허가구역 줄이 2개씩 있음(시 전체 아파트용·외국인용). 신통기획·공공재개발처럼 구역만 따로 묶은 곳은 3개 이상 (2026-12-25 확인: 공공재개발 20곳 중 20곳)
  모아타운은 '도로' 필지만 허가 대상인데 자료에는 전 필지에 표시되고, 종로·강남·서초는 다른 이유로 3개인 필지가 넓게 있음 → 바깥 비율과 견줘 구분 (rules.permit)"""
from statistics import median
import math
from shapely import STRtree, set_precision
from shapely.geometry import Point, mapping, shape
from shapely.ops import unary_union
from .common import rd, regions

CODE, BASE = '토지거래계약에관한허가구역', 2


def shares(feats, polys, loc):
    G, V = [], []
    for sgg in regions('seeded'):
        for d in rd(sgg, 'dongs.json') or []:
            p10 = d['properties']['emd_cd'] + '00'
            lu = rd(sgg, f'{p10}_landuse.json')
            code = {c for c, n in (lu or {}).get('_c', {}).items() if n == CODE}
            if not code: continue
            for k, f in loc.parcels(p10).items():
                if k in lu: G.append(shape(f['geometry']).representative_point()); V.append(sum(c in code for c, _ in lu[k]) > BASE)
    if not G: return 0
    t, n = STRtree(G), 0
    ratio = lambda g: (lambda ix: (sum(V[i] for i in ix) / len(ix) if len(ix) else 0, len(ix)))(t.query(g, predicate='contains'))
    for f in feats: f['properties'].pop('pz', None)
    for f in polys:
        i = f['properties'].get('zi')
        if i is None: continue
        g = shape(f['geometry']).buffer(0)
        (a, k), (b, _) = ratio(g), ratio(g.buffer(.0012).difference(g.buffer(.0002)))
        if k >= 3: feats[i]['properties']['pz'] = [round(a, 2), round(b, 2), k]; n += 1
    return n


def spread(j, G, K, R, T, ba, gap, taken=lambda a: False):
    """필지 j에서 시작해 허가구역 줄 수가 같거나 많은 이웃 필지로 번짐. 도로 등(R)은 건너고 gap m 안이면 이웃. → (면적 ÷ 고시 면적, 경계) 또는 (비율, None)"""
    A, d = lambda g: g.area * 88300 * 110540, gap * 1e-5
    seen, st, area, no = {j}, [j], 0, {}
    while st:
        a = st.pop(); area += A(G[a])
        if area > ba * 1.6: return 9, None
        for b in T.query(G[a], predicate='dwithin', distance=d):
            if b in seen or R[b] or K[b] < K[j]: continue
            if b not in no: no[b] = taken(b)
            if not no[b]: seen.add(b); st.append(b)
    u = unary_union([G[a].buffer(d * .55) for a in seen]).buffer(-d * .55)
    return A(u) / ba, u


def fill(polys, feats, loc):
    """신통기획·모아타운 후보지는 선정되면 구역만 따로 허가구역으로 묶음 → 그 덩어리가 고시 면적과 ±10% 안이면 구역 경계로 씀 (fs='허가').
    경계가 없거나 추정·의심인 곳, 대표 지번이 경계 밖인 곳(옆 구역 경계가 잘못 붙은 것)만. 2026-12-26: 고시 경계가 있는 38곳에서 겹침(IoU) 중간값 0.79"""
    of = {f['properties']['zi']: f for f in polys if 'zi' in f['properties']}
    pt = lambda i: Point(feats[i]['geometry']['coordinates'])
    far = {i for i, f in of.items() if not any(f['properties'].get(k) for k in ('approx', 'sus')) and shape(f['geometry']).distance(pt(i)) > 2e-5}
    need = {}
    sg = {g: c[:5] for (g, _), c in loc.dong.items()}
    for i, f in enumerate(feats):
        p = f['properties']
        if p.get('c') in ('신통기획', '모아타운') and p.get('ba') and p.get('gu') in sg and (i not in of or i in far or any(of[i]['properties'].get(k) for k in ('approx', 'sus'))): need.setdefault(sg[p['gu']], []).append(i)
    off = [(i, shape(f['geometry']).buffer(-1e-5)) for i, f in of.items() if i not in far and not any(f['properties'].get(k) for k in ('approx', 'sus'))]
    ot, hit, same = STRtree([g for _, g in off]), [], 0
    for sgg, I in need.items():
        G, K, R = [], [], []
        for d in rd(sgg, 'dongs.json') or []:
            p10 = d['properties']['emd_cd'] + '00'; lu = rd(sgg, f'{p10}_landuse.json')
            code = {c for c, n in (lu or {}).get('_c', {}).items() if n == CODE}
            if not code: continue
            for k, f in loc.parcels(p10).items():
                if k in lu: G.append(shape(f['geometry'])); K.append(sum(c in code and str(x) != '3' for c, x in lu[k])); R.append(str(f['properties'].get('jibun', '')).strip()[-1:] in tuple('도천구제'))  # 3 = 경계에 닿기만 함
        if not G: continue
        T = STRtree(G)
        for i in I:
            p, q = feats[i]['properties'], pt(i)
            c = [j for j in T.query(q, predicate='dwithin', distance=6e-4) if not R[j]]
            if not c: continue
            j = min(c, key=lambda j: G[j].distance(q)); ring = [K[a] < K[j] for a in T.query(q, predicate='dwithin', distance=.008) if not R[a]]
            if sum(ring) < .05 * len(ring): same += 1; continue  # 둘레 전체가 같은 이유로 묶여 구역을 가릴 수 없음
            tk = lambda a: any(off[o][1].contains(G[a].representative_point()) for o in ot.query(G[a].representative_point()))
            r, u = min((spread(j, G, K, R, T, p['ba'], g, tk) for g in (9, 6, 3, .3)), key=lambda x: abs(math.log(x[0])))
            if u is None or not .9 <= r <= 1.1: continue
            n = dict(type='Feature', geometry=mapping(set_precision(u, 1e-6)), properties={**{k: p[k] for k in ('n', 's', 'si', 'gu', 't', 'c') if k in p}, 'zi': i, 'fs': '허가'})
            if i in of: polys[next(k for k, f in enumerate(polys) if f is of[i])] = n
            else: polys.append(n)
            hit.append(f"{p['n']} {r:.2f}")
    left = [feats[i]['properties']['n'] for i in far if not any(h.startswith(feats[i]['properties']['n']) for h in hit)]
    print(f'허가구역 덩어리로 경계 찾음 {len(hit)}곳 {hit} · 가릴 수 없음 {same}곳 · 대표 지번이 경계 밖 {len(far)}곳 중 남은 곳 {left}', flush=True)
    return len(hit)
