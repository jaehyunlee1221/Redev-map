"""고시 경계가 없는 사업의 범위를 원 대신 '필지 모음'으로 추정: 대표 지번에서 가까운 필지부터 공고 면적만큼 모음
  도로는 건너가기 어렵게(다른 블록이면 거리 2.5배), 이미 고시된 다른 구역은 빼고, 재개발이면 큰 아파트·공원·학교·새 건물·큰 필지는 뒤로 미룸
  고시 경계를 아는 249곳에서 맞춰 본 결과(실제 경계와 겹치는 비율 중위, 원 → 필지 모음): 재건축 0.55 → 0.89 · 소규모 0.35 → 0.64 · 재개발 0.42 → 0.54"""
import numpy as np
from shapely import STRtree, buffer, union_all
from shapely.geometry import shape, Point, Polygon
from .features import circle, m_per_deg

ROAD = {'도로', '하천', '구거', '철도용지', '제방', '유지'}
K, OTHER, CLOSE = .9e-5, 2.5, 6  # 1m(도), 다른 블록 가중, 사이 도로를 메우는 폭(m)


def weight(p, apt):
    """필지가 구역에 들기 어려운 정도 (거리에 곱함)"""
    if apt: return 1
    w, nb = 1, p.get('nb') or 0
    if max(p.get('hh') or 0, p.get('ho') or 0) >= 100: w *= 4
    if p.get('jm') in ('공원', '학교용지', '임야', '묘지'): w *= 3
    if (p.get('ar') or 0) > 3000: w *= 1.5
    return w * (1.35 - .35 * min((p.get('no') or 0) / nb, 1) if nb else 1 if p.get('jm') in ('대', '잡종지', None) else 1.3)


def tidy(g, least, fill=True):
    """작은 조각(least 미만)과 작은 구멍을 없앰"""
    L = [x for x in getattr(g, 'geoms', [g]) if x.area]
    L = [x for x in L if x.area >= least] or [max(L, key=lambda x: x.area)] if L else []
    if fill: L = [Polygon(x.exterior, [h for h in x.interiors if Polygon(h).area >= least]) for x in L]
    return union_all(np.array(L, dtype=object)) if L else g


def grow(xy, area, items, known=(), apt=False, inside=None):
    """xy에서 area(㎡)만큼. items=[(도형, 속성)] 주변 필지, known=뺄 구역 도형들, inside=확실히 들어가는 부분(고시 경계 일부) → 도형 또는 None(못 맞춤)"""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    kx, ky = m_per_deg(xy[1])
    m2 = lambda g: g.area * kx * ky
    ot = STRtree(known) if len(known) else None
    P = [(g, p) for g, p in items if p.get('jm') not in ROAD and g.area and not (ot is not None and len(ot.query(g.representative_point(), predicate='within')))]
    if not P: return None
    G = np.array([g for g, _ in P], dtype=object)
    R = [g.representative_point() for g in G]
    t = STRtree(G)
    a, b = t.query(G, predicate='dwithin', distance=1.5 * K)
    bl = connected_components(coo_matrix((np.ones(len(a)), (a, b)), shape=(len(G),) * 2))[1]
    s = int(t.nearest(Point(xy)))
    if G[s].distance(Point(xy)) > 60 * K: return None
    C = np.array([((r.x - xy[0]) * kx, (r.y - xy[1]) * ky) for r in R])
    d = np.hypot(*C.T) * [weight(p, apt) for _, p in P] * np.where(bl == bl[s], 1, OTHER)
    if inside is not None: d[[inside.contains(r) for r in R]] = 0
    d[s] = 0
    o = np.argsort(d, kind='stable')
    close = lambda n: tidy(union_all(buffer(G[o[:n]], CLOSE * K, join_style='mitre')).buffer(-CLOSE * K, join_style='mitre'), .05 * area / kx / ky)
    lo, hi = 1, len(o)
    while lo < hi:
        m = (lo + hi) // 2
        if m2(close(m)) < area: lo = m + 1
        else: hi = m
    g = min((close(n) for n in {max(lo - 1, 1), lo}), key=lambda g: abs(m2(g) - area))
    if ot is not None: g = tidy(g.difference(union_all(np.array(known, dtype=object))).buffer(-K).buffer(K, join_style='mitre'), .05 * area / kx / ky, fill=False)
    return g if g.area and .6 <= m2(g) / area <= 1.6 else None


class Near:
    """좌표 둘레의 필지 (도형, 속성) — 빌드 결과(site/data/p)와 필지 원본에서"""
    def __init__(self, loc, dongs):  # dongs=[(법정동 코드 10자리, 도형)]
        from functools import lru_cache
        self.d, self.t = dongs, STRtree([g for _, g in dongs])
        self.dong = lru_cache(16)(lambda c: self._dong(loc, c))

    def _dong(self, loc, c):
        import json
        from .common import OUT
        f = OUT / 'p' / f'{c}.json'
        A = {p['p']: p for p in json.loads(f.read_text(encoding='utf-8'))} if f.exists() else {}
        G = [(shape(x['geometry']), A.get(k, {})) for k, x in loc.parcels(c).items()]
        return G, STRtree([g for g, _ in G])

    def __call__(self, xy, area):
        big, out = circle(*xy, max(area * 8, 40000), 8), []
        for j in self.t.query(big, predicate='intersects'):
            G, t = self.dong(self.d[j][0])
            out += [G[i] for i in t.query(big, predicate='intersects')]
        return out
