"""토지거래허가구역: 받아 둔 토지이용계획(전 필지)으로 구역마다 확인 → 구역 속성 pz = [안쪽 필지 중 묶인 비율, 바로 바깥 비율, 필지 수]
  서울·성남은 모든 필지에 허가구역 줄이 2개씩 있음(시 전체 아파트용·외국인용). 신통기획·공공재개발처럼 구역만 따로 묶은 곳은 3개 이상 (2026-12-25 확인: 공공재개발 20곳 중 20곳)
  모아타운은 '도로' 필지만 허가 대상인데 자료에는 전 필지에 표시되고, 종로·강남·서초는 다른 이유로 3개인 필지가 넓게 있음 → 바깥 비율과 견줘 구분 (rules.permit)"""
from statistics import median
from shapely import STRtree
from shapely.geometry import shape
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
