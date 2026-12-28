"""사업이 끝났을 때의 가치 (현재 시세 기준): 구역 주변 신축 아파트 실거래로 '새 아파트 84㎡ 지금 시세' 추정
  - 신축 = 준공 10년 이내, 최근 24개월 매매, 전용 59~114㎡ (계약 해제 제외)
  - 단지 위치: 실거래의 법정동·지번 → 필지 대표점 (redev.Locator)
  - 단지 규모(세대수): 건축물대장(그 지번의 동별 세대수 합). 같은 구 안에서 세대수가 클수록 ㎡당 시세가 얼마나 높은지(탄력성 β)를 추정
  - 같은 전용면적 기준: 단지마다 전용 59㎡형(55~64㎡)·84㎡형(80~89㎡)의 최근 거래 5건을 지금 시세로 맞춘 중간값
  - 비교 단지: 가까운 순이 아니라 세대수를 먼저 봄 (pick 참고). 한강 건너 제외, 거리·규모 유사도로 가중 → 규모 보정
    (그 평형 거래가 없으면 ㎡당 중위 × 면적으로 대신). 단지를 하나씩 숨기고 맞혀 보는 검증 오차를 로그와 화면에 표시
  - 입지 보정: 비교 단지들과의 역 거리·주변 공시지가 차이만큼 조정. 안 하면 입지가 처지는 구역을 5% 안팎 비싸게 보고, 수익률 순으로 세우면 그런 곳이 위로 몰림
  python -m pipeline.value  → site/data/zvalue.json {meta, z: {구역 index: {v59, v84, ppm, n, comps: [[단지, 거리m, 준공, 84 최근가, 84 거래월, 세대, 59 최근가, 59 거래월]]}}}"""
import json, math, statistics
from collections import defaultdict
from datetime import date
from .common import RAW, OUT, rd, regions
from .redev import Locator
from .metrics import pnu_of, num
from .index import build as price_index

M2 = lambda y: (111320 * math.cos(math.radians(y)), 110540)
BANDS = {59: (55, 64), 84: (80, 89)}  # 전용면적 평형 구간 (㎡)


def recent(band, now, n=5):
    """같은 평형의 최근 거래 n건을 지금 시세로 맞춘 중간값 → (가장 최근 연월, 쓴 거래 수, 금액). 1건만 쓰면 층·급매에 흔들려서 (검증 오차 7.4% → 6.1%)"""
    L = sorted(band, reverse=True)[:n]
    return L[0][0], len(L), round(statistics.median(x[2] * now(x[0]) for x in L) / 100) * 100


def complexes(loc, age=60):
    """준공 age년 이내 단지별 ㎡당 매매가 중위 (만원/㎡) + 위치. 비교 단지는 이 중 10년 이내(NEW)만, 구축까지는 동네 시세(Local)에 씀"""
    t = date.today()
    ym0 = (t.year - 2) * 100 + t.month  # 최근 24개월
    gu = {p10[:5]: g for (g, _), p10 in loc.dong.items()}
    agg = defaultdict(list)
    for p in (RAW / 'rtms').glob('*/*.json'):
        if int(p.stem) < ym0: continue
        for r in json.loads(p.read_text(encoding='utf-8')):
            try: amt, ar, by = float(r['dealAmount'].replace(',', '')), float(r['excluUseAr']), int(r['buildYear'] or 0)
            except ValueError: continue
            if r.get('cdealType') or not (55 <= ar <= 114) or t.year - by > age: continue
            agg[(p.parent.name, r['umdNm'], r['jibun'], r['aptNm'], by)].append((int(p.stem), int(r.get('dealDay') or 0), amt, ar))
    out, hh = [], {}
    now = price_index('rtms')  # 구별 실거래 지수로 지금 시세에 맞춤
    for (sgg, umd, jb, nm, by), v in agg.items():
        if not v: continue
        p5 = sgg
        last = {}
        for b, (lo, hi) in BANDS.items():  # 같은 평형의 가장 최근 거래
            band = [x for x in v if lo <= x[3] < hi]
            if band: last[b] = recent(band, lambda ym: now(p5, ym))  # (연월, 거래 수, 금액)
        pn = statistics.median(a / ar * now(p5, ym) for ym, _, a, ar in sorted(v, reverse=True)[:12])  # 평형 상관없이 최근 거래 12건을 지금 시세로
        v = [a / ar for _, _, a, ar in v]
        xy, _ = loc.find(gu.get(sgg), f'{umd} {jb}')
        if not xy: continue
        _, p10, san, bun, ji = loc.split(gu.get(sgg), f'{umd} {jb}')
        h = None
        if p10 and bun is not None:  # 단지 세대수 = 그 지번에 등록된 동들의 세대수 합 (건축물대장)
            if p10 not in hh:
                hh[p10] = defaultdict(int)
                for b in rd(sgg, f'{p10}_bldgs.json') or []: hh[p10][pnu_of(b)] += int(num(b.get('hhldCnt')))
            h = hh[p10].get(f'{p10}{"2" if san else "1"}{bun:04d}{ji:04d}') or None
        out.append(dict(n=nm, by=by, x=xy[0], y=xy[1], ppm=statistics.median(v), k=len(v), hh=h, sgg=sgg, last=last, pn=pn, pnu=f'{p10}{"2" if san else "1"}{bun:04d}{ji:04d}' if p10 and bun is not None else None))
    return out


def size_beta(cs):
    """같은 구 안에서 log(㎡당 시세) ~ β·log(세대수) 기울기 (구별 평균을 빼서 입지 차이 제거). 0~0.2로 제한"""
    by = defaultdict(list)
    for c in cs:
        if c['hh'] and c['hh'] >= 30: by[c['sgg']].append((math.log(c['hh']), math.log(c['ppm'])))
    xs, ys = [], []
    for v in by.values():
        if len(v) < 3: continue
        mx, my = sum(a for a, _ in v) / len(v), sum(b for _, b in v) / len(v)
        xs += [a - mx for a, _ in v]; ys += [b - my for _, b in v]
    if len(xs) < 20: return 0.0, len(xs)
    b = sum(x * y for x, y in zip(xs, ys)) / sum(x * x for x in xs)
    print(f'단지 규모 탄력성 추정값 {b:.3f} (0~0.2로 제한해 사용)', flush=True)
    return min(max(b, 0.0), 0.2), len(xs)


HAN = [(126.80, 37.585), (126.85, 37.567), (126.90, 37.545), (126.93, 37.533), (126.96, 37.516), (126.985, 37.512), (127.01, 37.528),
       (127.03, 37.537), (127.06, 37.527), (127.09, 37.522), (127.11, 37.535), (127.13, 37.553), (127.18, 37.573)]  # 한강 중심선 근사


def north(x, y):  # 한강 북쪽인지 (강 건너 단지는 가까워도 시세권이 다름)
    if x <= HAN[0][0]: return y > HAN[0][1]
    for (x1, y1), (x2, y2) in zip(HAN, HAN[1:]):
        if x <= x2: return y > y1 + (y2 - y1) * (x - x1) / (x2 - x1)
    return y > HAN[-1][1]


def size_adj(zh, hh, beta):
    """단지 규모 보정 배율 (구역 계획 세대 vs 비교 단지). 세대수 차이는 1.5배까지만 반영 → 최대 ±8% 정도.
    단지를 숨기고 맞힌 검증(464건, 2026-12): 3배까지 반영하면 비교 단지보다 훨씬 큰 곳을 5~8% 비싸게 봄, 1.5배면 -1%"""
    return min(max(zh / hh, 1 / 1.5), 1.5) ** beta if zh and hh and beta else 1.0


def small_table(cs, beta):
    """100세대 미만 새 단지가 위 방식으로 맞힌 값보다 실제로 얼마나 싸게 팔리는지 → {세대 구간 가운데: 배율}. 표본 15곳 미만이면 보정 안 함"""
    out = {}
    for lo, hi, mid in ((1, 50, 35), (50, 100, 70)):
        e = []
        for c in cs:
            if not c['hh'] or not lo <= c['hh'] < hi: continue
            for b in BANDS:
                S = pick(c['x'], c['y'], c['hh'], cs, b, c, c['sgg'])[0] if b in c['last'] else []
                S = [s for s in S if (s[1]['hh'] or 0) >= 100]
                if len(S) >= 2: e.append(c['last'][b][2] / wgeo([(s['last'][b][2] * size_adj(c['hh'], s['hh'], beta), w) for _, s, w in S]))
        if len(e) >= 15: out[mid] = min(1.0, round(statistics.median(e), 3))
        print(f'  {lo}~{hi - 1}세대 신축: 실제 ÷ 추정 중위 {statistics.median(e) if e else 0:.2f} ({len(e)}건)', flush=True)
    return out


def small_adj(zh, tab):
    """계획 세대수가 100 미만이면 할인 배율 (구간 사이는 로그로 이어 붙임), 120세대부터 1"""
    if not zh or not tab: return 1.0
    P = sorted(tab.items()) + [(120, 1.0)]
    if zh <= P[0][0]: return P[0][1]
    for (a, x), (b, y) in zip(P, P[1:]):
        if zh <= b: return round(x + (y - x) * math.log(zh / a) / math.log(b / a), 3)
    return 1.0


TIERS = ((300, 3000), (300, 4000), (150, 3000))  # (최소 세대수, 반경 m): 위에서부터 3곳 이상 되는 조건을 씀
TOP = 6


def wgeo(vw):
    """가중 기하평균: 한 곳만 유난히 비싼 단지(여의도·반포 등)에 덜 끌려감"""
    return math.exp(sum(w * math.log(v) for v, w in vw) / sum(w for _, w in vw))


def pick(x, y, zh, cs, band=None, skip=None, sgg=None):
    """비교 단지 고르기 → ([(거리, 단지, 가중치)], 조건 번호). 가깝다는 이유로 소단지를 쓰지 않음
      - 강 건너는 제외. 최소 세대수를 먼저 맞추고, 구역 계획이 300세대 미만이면 작은 단지(100세대~)부터
      - 가중치 = 거리 제곱 반비례(500m까지는 같음) × 규모 유사도(로그 세대수 차이) × 같은 구면 2배
    조건을 못 채우면 2km 안 아무 신축으로 하고 조건 번호 9 (화면에 '비교 단지 부족')"""
    kx, ky = M2(y)
    side = north(x, y)
    L = [(math.hypot((c['x'] - x) * kx, (c['y'] - y) * ky), c) for c in cs if c is not skip and (band is None or band in c['last']) and north(c['x'], c['y']) == side]
    ref = min(max(zh or 1000, 100), 3000)
    w = lambda d, c: (2 if sgg and c['sgg'] == sgg else 1) * (500 / max(d, 500)) ** 2 * math.exp(-(math.log(ref / max(c['hh'] or 50, 20)) ** 2) / 2)
    tiers = ((100, 2000),) + TIERS if zh and zh < 300 else TIERS
    for t, (hmin, dmax) in enumerate(tiers):
        S = [(d, c, w(d, c)) for d, c in L if (c['hh'] or 0) >= hmin and d <= dmax]
        if len(S) >= 3: return sorted(S, key=lambda s: -s[2])[:TOP], t
    S = [(d, c, w(d, c)) for d, c in L if d <= 2000]
    return sorted(S, key=lambda s: -s[2])[:TOP], 9


def pick_old(x, y, cs, band, skip=None):  # 예전 방식 (2km 안 가장 가까운 5곳) — 검증 비교용
    kx, ky = M2(y)
    L = sorted(((math.hypot((c['x'] - x) * kx, (c['y'] - y) * ky), c) for c in cs if c is not skip and band in c['last']), key=lambda t: t[0])
    return [(d, c, 1 / max(d, 200)) for d, c in L if d <= 2000][:5]


def backtest(cs, beta, b=84):
    """300세대 이상 신축 단지를 하나씩 숨기고 나머지로 84㎡ 가격을 맞혀 봄 → 오차 (예전 방식 vs 지금 방식)"""
    T = [c for c in cs if (c['hh'] or 0) >= 300 and b in c['last']]
    e = {'예전': [], '지금': []}
    adj = lambda S, zh: [(c['last'][b][2] * size_adj(zh, c['hh'], beta), w) for _, c, w in S]
    mean = lambda vw: sum(v * w for v, w in vw) / sum(w for _, w in vw)
    for c in T:
        o, n = pick_old(c['x'], c['y'], cs, b, c), pick(c['x'], c['y'], c['hh'], cs, b, c, c['sgg'])[0]
        if not o or not n: continue
        for k, S, f in (('예전', o, mean), ('지금', n, wgeo)): e[k].append(f(adj(S, c['hh'])) / c['last'][b][2] - 1)
    q = lambda v: dict(n=len(v), mape=round(statistics.median(abs(x) for x in v), 3), bias=round(statistics.median(v), 3), over20=round(sum(abs(x) > .2 for x in v) / len(v), 3))
    return {k: q(v) for k, v in e.items() if v}


class Local:
    """동네 시세: 반경 3km의 모든 아파트(구축 포함)를 연식·세대수·역 거리·땅값·평형 차이만큼 맞춘 뒤 가까운 순으로 크게 가중해 '여기 새 아파트라면' 값을 냄.
    신축 비교 단지(pick)만 쓰면 근처에 300세대 이상 새 단지가 없는 동네를 2~3km 떨어진 비싼 곳과 견주게 됨.
    신축 618건을 숨기고 맞힌 결과(2026-12-25, 구를 통째로 빼고 계수를 정함): 1km 안에 비교 단지가 없는 56건 중간 오차 13.5 → 8.1%, 100~299세대에서 20% 넘게 비싸게 본 비율 22 → 6%"""
    AGE, AT, H = (0, 3, 6, 10, 15, 20, 25, 30, 35, 40, 60), 5, 200  # 연식 마디, 완공 뒤 값으로 볼 연식(비교 단지들의 평균에 가깝게), 거리 완충 m

    def __init__(self, cs):
        import numpy as np
        self.np, self.Y = np, date.today().year
        self.rec = [(c, b, math.log(c['last'][b][2] / b)) for b in BANDS for c in cs if b in c['last'] and (c['hh'] or 0) >= 30 and c.get('loc')]
        self.ok = len(self.rec) >= 500
        if not self.ok: return
        self.P = np.array([[c['x'] * 88300, c['y'] * 110540] for c, *_ in self.rec]); self.y = np.array([r[2] for r in self.rec])
        self.age = np.array([self.Y - c['by'] for c, *_ in self.rec]); self.hh = np.array([c['hh'] for c, *_ in self.rec])
        self.F = np.array([self.feat(self.Y - c['by'], c['hh'], b, c['loc']) for c, b, _ in self.rec])
        self.N = np.array([north(c['x'], c['y']) for c, *_ in self.rec]); self.id = np.array([id(c) for c, *_ in self.rec]); self.gu = np.array([c['sgg'] for c, *_ in self.rec])
        self.X, self.E, self.G = self.diffs()
        self.B = self.fit()

    def feat(self, age, hh, b, loc):
        np = self.np
        return [np.interp(age, self.AGE, np.eye(len(self.AGE))[k]) for k in range(1, len(self.AGE))] + [math.log(min(hh, 2000)), max(0., math.log(300 / hh)), float(b == 84), *loc]

    def diffs(self, near=1200):
        """1.2km 안 이웃들의 평균과의 차이 (입지 차이를 지움)"""
        np, X, E, G = self.np, [], [], []
        for i in range(len(self.y)):
            d = np.hypot(*(self.P - self.P[i]).T)
            j = (d < near) & (self.id != self.id[i]) & (self.N == self.N[i])
            if j.sum() >= 4: X.append(self.F[i] - self.F[j].mean(0)); E.append(self.y[i] - self.y[j].mean()); G.append(self.gu[i])
        return np.array(X), np.array(E), np.array(G)

    def fit(self, skip=None):
        np, k = self.np, self.F.shape[1]
        m = self.G != skip
        return np.linalg.lstsq(np.vstack([self.X[m], .3 * np.eye(k)]), np.r_[self.E[m], np.zeros(k)], rcond=None)[0]

    def at(self, x, y, hh, b, loc, age=None, me=None, B=None, far=3000):
        """→ (전용 b㎡ 값 만원, 쓴 단지 수) 또는 None"""
        np = self.np
        if not self.ok or not loc: return None
        B = self.B if B is None else B
        d = np.hypot(*(self.P - np.array([x * 88300, y * 110540])).T)
        j = np.where((d < far) & (self.N == north(x, y)) & (self.id != (id(me) if me else 0)))[0]
        if len(j) < 8: return None
        w = 1 / (d[j] ** 2 + self.H ** 2) * np.where(self.age[j] <= 10, 3, np.where(self.age[j] <= 20, 1.5, np.where(self.age[j] >= 30, .3, 1))) * np.sqrt(np.minimum(self.hh[j], 1000) / 300)
        o = np.argsort(-w)[:25]; j, w = j[o], w[o]
        e = self.y[j] - self.F[j] @ B; m = np.average(e, weights=w)
        return b * math.exp(float(np.array(self.feat(self.AT if age is None else age, max(hh or 500, 30), b, loc)) @ B + np.average(np.clip(e, m - .4, m + .4), weights=w))), len({self.id[k] for k in j})


def mix_w(hh, near): return 0 if hh and hh < 300 else .5 if near <= 1000 else .3


def mix(old, loc, hh, near):
    """신축 비교(old)와 동네 시세(loc)를 섞음: 300세대 이상이고 1km 안에 비교 단지가 있으면 반반, 멀면 비교 단지를 30%만, 300세대 미만은 동네 시세만"""
    if not loc: return old
    a = mix_w(hh, near)
    return math.exp(a * math.log(old) + (1 - a) * math.log(loc))


def mix_test(L, cs, beta, lk, tab):
    """신축을 하나씩 숨기고(계수는 그 구를 빼고) 섞은 값으로 맞힌 결과 → {평형 구분 없이: {n, mape, over20, high20, bias}}, 100세대 미만 할인 배율"""
    if not L.ok: return None, 1.0
    K, R = {g: L.fit(g) for g in {c['sgg'] for c in cs}}, []
    for b in BANDS:
        for c in cs:
            if b not in c['last'] or (c['hh'] or 0) < 30 or not c.get('loc'): continue
            S = pick(c['x'], c['y'], c['hh'], cs, b, c, c['sgg'])[0]
            q = L.at(c['x'], c['y'], c['hh'], b, c['loc'], L.Y - c['by'], c, K[c['sgg']])
            if not S or not q: continue
            old = wgeo([(s['last'][b][2] * size_adj(c['hh'], s['hh'], beta) * loc_adj(c['loc'], s.get('loc'), lk), w) for _, s, w in S]) * small_adj(c['hh'], tab)
            R.append((c['hh'], old / c['last'][b][2] - 1, mix(old, q[0], c['hh'], min(d for d, *_ in S)) / c['last'][b][2] - 1))
    small = [r[2] for r in R if r[0] < 100]
    k = min(1.0, round(1 / (1 + statistics.median(small)), 3)) if len(small) >= 20 else 1.0
    def q(E): return dict(n=len(E), mape=round(statistics.median(map(abs, E)), 3), bias=round(statistics.median(E), 3), over20=round(sum(abs(x) > .2 for x in E) / len(E), 3), high20=round(sum(x > .2 for x in E) / len(E), 3))
    for nm, f in (('전체', lambda h: True), ('300세대+', lambda h: h >= 300), ('100~299세대', lambda h: 100 <= h < 300), ('100세대 미만', lambda h: h < 100)):
        E = [r for r in R if f(r[0])]
        if E: print(f'  신축 시세 검증 {nm}: 비교 단지만 {q([r[1] for r in E])} → 동네 시세와 섞음 {q([r[2] for r in E])}', flush=True)
    return q([r[2] for r in R]), k


def land_points():
    """단독·빌라가 서는 크기(40~400㎡)의 '대' 필지 → (좌표 배열, 공시지가 배열)"""
    import numpy as np
    xy, gj = [], []
    for sgg in regions('seeded'):
        for d in rd(sgg, 'dongs.json') or []:
            p10 = d['properties']['emd_cd'] + '00'
            own = rd(sgg, f'{p10}_owners.json') or {}
            for f in (rd(sgg, f'{p10}_parcels.json') or []) if own else []:
                q = own.get(f['properties']['pnu'])
                if not q or not isinstance(q, dict) or q.get('jm') != '대' or not q.get('gj') or not 40 <= (q.get('ar') or 0) <= 400: continue
                c = f['geometry']['coordinates']
                while isinstance(c[0][0], (list, tuple)): c = c[0]
                xy.append((sum(p[0] for p in c) / len(c), sum(p[1] for p in c) / len(c))); gj.append(q['gj'])
    return np.array(xy), np.array(gj, float)


def locator():
    """→ f(x, y) = (log 지하철역 거리, log 반경 600m 주택지 공시지가 중위) 또는 None. 자료가 없으면 None만 돌려줌"""
    import numpy as np
    from shapely import STRtree, points
    p = RAW / 'stations.json'
    st = np.array([(s['x'], s['y']) for s in json.loads(p.read_text(encoding='utf-8'))]) if p.exists() else np.empty((0, 2))
    xy, gj = land_points()
    if not len(st) or not len(xy): return lambda x, y: None
    K = np.array([88300, 110540]); t = STRtree(points(xy * K))  # 서울 위도에서 도 → m
    def f(x, y):
        q = np.array([x, y]) * K
        for r in (600, 1200, 2000):  # 아파트만 모인 곳(잠실·여의도·올림픽선수촌)은 600m 안에 주택지가 없어 넓혀 봄. 못 재면 입지 보정과 동네 시세가 통째로 빠져 크게 낮게 나옴
            i = t.query(points(q), predicate='dwithin', distance=r)
            if len(i) >= 20: break
        else: return None
        return math.log(min(max(float(np.min(np.hypot(*(st * K - q).T))), 200), 2500)), math.log(float(np.median(gj[i])))
    return f


def loc_rows(cs, beta):
    """300세대 이상 신축을 하나씩 숨기고 맞혔을 때 (log 실제/추정, 역 거리 차이, 땅값 차이, 구). 차이 = 그 단지 − 비교 단지들의 가중 평균"""
    out = []
    for b in BANDS:
        for c in cs:
            if (c['hh'] or 0) < 300 or b not in c['last'] or not c.get('loc'): continue
            S = [s for s in pick(c['x'], c['y'], c['hh'], cs, b, c, c['sgg'])[0] if s[1].get('loc')]
            if not S: continue
            W = sum(w for *_, w in S); dif = [c['loc'][k] - sum(w * s['loc'][k] for _, s, w in S) / W for k in (0, 1)]
            out.append((math.log(c['last'][b][2] / wgeo([(s['last'][b][2] * size_adj(c['hh'], s['hh'], beta), w) for _, s, w in S])), *dif, c['sgg'], b))
    return out


def loc_fit(R):
    """입지 보정 계수 (역 거리, 땅값). 비교 단지보다 역에서 멀거나 땅값이 싼 곳은 실제로 더 싸게 팔림. 표본이 적으면 0"""
    if len(R) < 100: return 0.0, 0.0
    import numpy as np
    k = np.linalg.lstsq(np.array([r[1:3] for r in R]), np.array([r[0] for r in R]), rcond=None)[0]
    return min(max(float(k[0]), -.12), 0.0), min(max(float(k[1]), 0.0), .5)


def loc_adj(z, c, k):
    """비교 단지 c의 값을 구역 z의 입지로 옮기는 배율 (±15% 안팎까지)"""
    if not z or not c or not any(k): return 1.0
    lim = lambda v, m: min(max(v, -m), m)  # 검증에 나온 차이 범위를 넘으면 그 끝까지만 (상업지 땅값으로 시세를 부풀리지 않게)
    return math.exp(k[0] * lim(z[0] - c[0], 1.2) + k[1] * lim(z[1] - c[1], .35))


def loc_test(R):
    """계수를 정할 때 그 구를 통째로 빼고 맞힌 오차 → 84㎡ {보정 전, 보정 후}: 중간 오차, 20% 넘게 틀린 비율, 입지가 처지는 곳(땅값 차이 하위 1/6)의 치우침"""
    T = [r for r in R if r[4] == 84]
    if len(R) < 100 or len(T) < 30: return None
    K = {g: loc_fit([r for r in R if r[3] != g]) for g in {r[3] for r in R}}
    low = sorted(r[2] for r in T)[len(T) // 6]
    def q(f):
        e = [(math.exp(f(r) - r[0]) - 1, r[2] <= low) for r in T]
        return dict(n=len(e), mape=round(statistics.median(abs(x) for x, _ in e), 3), over20=round(sum(abs(x) > .2 for x, _ in e) / len(e), 3), low=round(statistics.median(x for x, l in e if l), 3))
    return dict(전=q(lambda r: 0), 후=q(lambda r: K[r[3]][0] * r[1] + K[r[3]][1] * r[2]))


MOA_HH = 200  # 모아타운은 통째로 한 단지가 아니라 조합별로 지어짐 (서울 가로주택 중위 166세대) → 대단지 값으로 보지 않음


def main():
    loc = Locator()
    al = complexes(loc)
    where = locator()
    for c in al: c['loc'] = where(c['x'], c['y'])
    cs = [c for c in al if date.today().year - c['by'] <= 10]  # 비교 단지(신축)
    beta, nb = size_beta(cs)
    bt = backtest(cs, beta)
    LR = loc_rows(cs, beta); lk, lt = loc_fit(LR), loc_test(LR)
    print(f'입지 보정 계수: 역 거리 {lk[0]:.3f}, 땅값 {lk[1]:.3f} ({len(LR)}건) · 검증 {lt}', flush=True)
    print('검증(300세대+ 단지를 숨기고 84㎡ 맞히기):', bt, flush=True)
    tab = small_table(cs, beta)
    L0 = Local(al); mt, ks = mix_test(L0, cs, beta, lk, tab)
    print(f'동네 시세: 아파트 {len(al)}곳 · 100세대 미만 추가 배율 {ks}', flush=True)
    zs = json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']
    out, tc, code = {}, defaultdict(int), {g: p10[:5] for (g, _), p10 in loc.dong.items()}
    for i, f in enumerate(zs):
        x, y = f['geometry']['coordinates']
        pr = f['properties']
        zh = pr.get('bh') or pr.get('pu') or (round(pr['ba'] * 2.5 * 0.8 / 95) if pr.get('ba') else None)  # 계획 세대 (없으면 면적×용적률 250%로 추정)
        if pr.get('c') == '모아타운' and zh: zh = min(zh, MOA_HH)
        sgg = code.get(pr.get('gu'))
        S, tier = pick(x, y, zh, cs, sgg=sgg)
        if not S: continue
        tc[tier] += 1
        sm = small_adj(zh, tab)
        zl = where(x, y)
        adj = lambda c: loc_adj(zl, c.get('loc'), lk) * size_adj(zh, c['hh'], beta) * (sm if (c['hh'] or 0) >= 100 else 1)  # 소단지끼리 비교할 때는 이미 싸므로 안 깎음
        ppm0, ppm = (wgeo([(c['ppm'] * (adj(c) if a else 1), w) for _, c, w in S]) for a in (0, 1))
        lf = wgeo([(loc_adj(zl, c.get('loc'), lk), w) for _, c, w in (pick(x, y, zh, cs, 84, sgg=sgg)[0] or S)])  # 화면 설명용 (84㎡ 기준)
        o = dict(ppm=round(ppm), n=len(S), hh=zh, hest=0 if (pr.get('bh') or pr.get('pu')) else 1, adj=round(ppm / ppm0 - 1, 3), q=tier, **({'sm': sm} if sm < 1 else {}), **({'lf': round(lf, 3)} if abs(lf - 1) >= .005 else {}))
        for b in BANDS:
            L, _ = pick(x, y, zh, cs, b, sgg=sgg)
            if L:
                o[f'v{b}'] = round(wgeo([(c['last'][b][2] * adj(c), w) for _, c, w in L]) / 100) * 100
                o[f'n{b}'] = len(L)
                S += [t for t in L if not any(t[1] is u[1] for u in S)]
            else:
                o[f'v{b}'] = round(ppm * b / 100) * 100; o[f'n{b}'] = 0  # 그 평형 거래가 없으면 ㎡당 중위로
        dn = min(d for d, *_ in S)
        for b in BANDS:  # 동네 시세(구축까지)와 섞음. c = 비교 단지로만 본 값, l = 동네 시세, r = 최종 ÷ c
            q = L0.at(x, y, zh, b, zl)
            if not q: continue
            k = ks if zh and zh < 100 else 1
            c0, lv = o[f'v{b}'], q[0] * k
            v = min(mix(c0, lv, zh, dn), c0 * (1.5 if zh and zh >= 300 else 1.25))  # 올리는 쪽 한도: 작은 사업은 +25%, 300세대 이상은 +50% (목동·용산처럼 가까운 새 아파트가 없는 곳. 외부 분석 43곳과 견줘 과하게 높아지는 곳 없음)
            if zh and zh < 300 and b == 84: t = L0.at(x, y, 300, b, zl); o['sm'] = round(min(lv / t[0], 1), 3)  # 소단지 할인 (짓는 값은 비슷하므로 분양가 계산에서 되돌림)
            o[f'c{b}'], o[f'l{b}'], o[f'v{b}'], o[f'r{b}'], o['ln'] = c0, round(lv / 100) * 100, round(v / 100) * 100, round(v / c0, 3), q[1]; o['w'] = mix_w(zh, dn)
        nr = sorted((math.hypot((c['x'] - x) * 88300, (c['y'] - y) * 110540), id(c), c) for c in al if (c['hh'] or 0) >= 100 and c['last'] and abs(c['x'] - x) < .012 and abs(c['y'] - y) < .0095 and north(c['x'], c['y']) == north(x, y))[:4]
        if nr: o['near'] = [[c['n'], round(d), c['by'], c['hh'], *(c['last'][b][2] if b in c['last'] else None for b in (84, 59))] for d, _, c in nr if d <= 1000]  # 눈으로 견줄 가까운 아파트 (연식 무관)
        lp = lambda c, b: list(c['last'][b][::2]) if b in c['last'] else [None, None]  # [연월, 금액]
        # [단지, 거리, 준공, 84 최근가, 84 월, 세대, 59 최근가, 59 월, 가중치, 규모 보정] — 지도에서 단지를 빼고 다시 계산할 수 있게
        o['comps'] = [[c['n'], round(d), c['by'], lp(c, 84)[1], lp(c, 84)[0], c['hh'], lp(c, 59)[1], lp(c, 59)[0], round(w * 1e6), round(adj(c), 3)] for d, c, w in sorted(S, key=lambda t: -t[2])]
        out[str(i)] = o
    meta = dict(basis='준공 10년 이내 단지 중 세대수가 충분하고 규모가 비슷한 곳(기본 300세대 이상, 3km 안, 한강 건너 제외)의 같은 평형 최근 매매 5건을 지금 시세로 맞춘 중간값(24개월 안). 거리(가까울수록 크게)와 규모 유사도로 가중한 기하평균에, 비교 단지보다 역에서 멀거나 주변 땅값(공시지가)이 싼 만큼 낮추고, 반경 3km의 모든 아파트를 연식·세대수·역·땅값 차이만큼 맞춘 동네 시세와 섞음',
                n_complex=len(cs), beta=round(beta, 3), n_beta=nb, asof=str(date.today()), bt=mt or (lt or {}).get('후') or bt.get('지금'))
    (OUT / 'zvalue.json').write_text(json.dumps(dict(meta=meta, z=out), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'신축 비교 단지 {len(cs)}곳 (세대수 확인 {sum(1 for c in cs if c["hh"])}, 300세대+ {sum(1 for c in cs if (c["hh"] or 0) >= 300)}) · β={beta:.3f} (단지 {nb}곳) → 구역 {len(out)}/{len(zs)}곳 · 조건별 {dict(tc)} (9=비교 단지 부족)', flush=True)
    vs = sorted(v['v84'] for v in out.values())
    if vs: print(f"  84㎡ 중위 {vs[len(vs) // 2] / 1e4:.1f}억 (10% {vs[len(vs) // 10] / 1e4:.1f}억 ~ 90% {vs[len(vs) * 9 // 10] / 1e4:.1f}억)", flush=True)


    def newval(x, y, zh, sgg, me=None):
        """아무 자리나 '여기 새 아파트라면' 값 → {59, 84}. 구역 계산과 같은 방식"""
        zl, o = where(x, y), {}
        for b in BANDS:
            S = [t for t in pick(x, y, zh, cs, b, me, sgg)[0] if t[1] is not me]
            c0 = wgeo([(c['last'][b][2] * loc_adj(zl, c.get('loc'), lk) * size_adj(zh, c['hh'], beta), w) for _, c, w in S]) if S else None
            q = L0.at(x, y, zh, b, zl, me=me)
            if c0 and q: o[b] = min(mix(c0, q[0], zh, min(t[0] for t in S)), c0 * (1.5 if zh >= 300 else 1.25))
            elif c0 or q: o[b] = c0 or q[0]
            else: return None
        return {b: round(v / 100) * 100 for b, v in o.items()}
    try:
        from .oldapt import run, check
        check(al, newval); run(al, newval)
    except Exception:
        import traceback; traceback.print_exc()  # 오래된 아파트가 실패해도 구역 시세는 그대로

if __name__ == '__main__':
    main()
