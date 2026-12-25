"""사업이 끝났을 때의 가치 (현재 시세 기준): 구역 주변 신축 아파트 실거래로 '새 아파트 84㎡ 지금 시세' 추정
  - 신축 = 준공 10년 이내, 최근 24개월 매매, 전용 59~114㎡ (계약 해제 제외)
  - 단지 위치: 실거래의 법정동·지번 → 필지 대표점 (redev.Locator)
  - 단지 규모(세대수): 건축물대장(그 지번의 동별 세대수 합). 같은 구 안에서 세대수가 클수록 ㎡당 시세가 얼마나 높은지(탄력성 β)를 추정
  - 같은 전용면적 기준: 단지마다 전용 59㎡형(55~64㎡)·84㎡형(80~89㎡)의 최근 거래 5건을 지금 시세로 맞춘 중간값
  - 비교 단지: 가까운 순이 아니라 세대수를 먼저 봄 (pick 참고). 한강 건너 제외, 거리·규모 유사도로 가중 → 규모 보정
    (그 평형 거래가 없으면 ㎡당 중위 × 면적으로 대신). 단지를 하나씩 숨기고 맞혀 보는 검증 오차를 로그와 화면에 표시
  python -m pipeline.value  → site/data/zvalue.json {meta, z: {구역 index: {v59, v84, ppm, n, comps: [[단지, 거리m, 준공, 84 최근가, 84 거래월, 세대, 59 최근가, 59 거래월]]}}}"""
import json, math, statistics
from collections import defaultdict
from datetime import date
from .common import RAW, OUT, rd
from .redev import Locator
from .metrics import pnu_of, num
from .index import build as price_index

M2 = lambda y: (111320 * math.cos(math.radians(y)), 110540)
BANDS = {59: (55, 64), 84: (80, 89)}  # 전용면적 평형 구간 (㎡)


def recent(band, now, n=5):
    """같은 평형의 최근 거래 n건을 지금 시세로 맞춘 중간값 → (가장 최근 연월, 쓴 거래 수, 금액). 1건만 쓰면 층·급매에 흔들려서 (검증 오차 7.4% → 6.1%)"""
    L = sorted(band, reverse=True)[:n]
    return L[0][0], len(L), round(statistics.median(x[2] * now(x[0]) for x in L) / 100) * 100


def complexes(loc):
    """신축 단지별 ㎡당 매매가 중위 (만원/㎡) + 위치"""
    t = date.today()
    ym0 = (t.year - 2) * 100 + t.month  # 최근 24개월
    gu = {p10[:5]: g for (g, _), p10 in loc.dong.items()}
    agg = defaultdict(list)
    for p in (RAW / 'rtms').glob('*/*.json'):
        if int(p.stem) < ym0: continue
        for r in json.loads(p.read_text(encoding='utf-8')):
            try: amt, ar, by = float(r['dealAmount'].replace(',', '')), float(r['excluUseAr']), int(r['buildYear'] or 0)
            except ValueError: continue
            if r.get('cdealType') or not (55 <= ar <= 114) or t.year - by > 10: continue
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
        out.append(dict(n=nm, by=by, x=xy[0], y=xy[1], ppm=statistics.median(v), k=len(v), hh=h, sgg=sgg, last=last))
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


def main():
    loc = Locator()
    cs = complexes(loc)
    beta, nb = size_beta(cs)
    bt = backtest(cs, beta)
    print('검증(300세대+ 단지를 숨기고 84㎡ 맞히기):', bt, flush=True)
    tab = small_table(cs, beta)
    zs = json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']
    out, tc, code = {}, defaultdict(int), {g: p10[:5] for (g, _), p10 in loc.dong.items()}
    for i, f in enumerate(zs):
        x, y = f['geometry']['coordinates']
        pr = f['properties']
        zh = pr.get('bh') or pr.get('pu') or (round(pr['ba'] * 2.5 * 0.8 / 95) if pr.get('ba') else None)  # 계획 세대 (없으면 면적×용적률 250%로 추정)
        sgg = code.get(pr.get('gu'))
        S, tier = pick(x, y, zh, cs, sgg=sgg)
        if not S: continue
        tc[tier] += 1
        sm = small_adj(zh, tab)
        adj = lambda c: size_adj(zh, c['hh'], beta) * (sm if (c['hh'] or 0) >= 100 else 1)  # 소단지끼리 비교할 때는 이미 싸므로 안 깎음
        ppm0, ppm = (wgeo([(c['ppm'] * (adj(c) if a else 1), w) for _, c, w in S]) for a in (0, 1))
        o = dict(ppm=round(ppm), n=len(S), hh=zh, hest=0 if (pr.get('bh') or pr.get('pu')) else 1, adj=round(ppm / ppm0 - 1, 3), q=tier, **({'sm': sm} if sm < 1 else {}))
        for b in BANDS:
            L, _ = pick(x, y, zh, cs, b, sgg=sgg)
            if L:
                o[f'v{b}'] = round(wgeo([(c['last'][b][2] * adj(c), w) for _, c, w in L]) / 100) * 100
                o[f'n{b}'] = len(L)
                S += [t for t in L if not any(t[1] is u[1] for u in S)]
            else:
                o[f'v{b}'] = round(ppm * b / 100) * 100; o[f'n{b}'] = 0  # 그 평형 거래가 없으면 ㎡당 중위로
        lp = lambda c, b: list(c['last'][b][::2]) if b in c['last'] else [None, None]  # [연월, 금액]
        # [단지, 거리, 준공, 84 최근가, 84 월, 세대, 59 최근가, 59 월, 가중치, 규모 보정] — 지도에서 단지를 빼고 다시 계산할 수 있게
        o['comps'] = [[c['n'], round(d), c['by'], lp(c, 84)[1], lp(c, 84)[0], c['hh'], lp(c, 59)[1], lp(c, 59)[0], round(w * 1e6), round(adj(c), 3)] for d, c, w in sorted(S, key=lambda t: -t[2])]
        out[str(i)] = o
    meta = dict(basis='준공 10년 이내 단지 중 세대수가 충분하고 규모가 비슷한 곳(기본 300세대 이상, 3km 안, 한강 건너 제외)의 같은 평형 최근 매매 5건을 지금 시세로 맞춘 중간값(24개월 안). 거리(가까울수록 크게)와 규모 유사도로 가중한 기하평균',
                n_complex=len(cs), beta=round(beta, 3), n_beta=nb, asof=str(date.today()), bt=bt.get('지금'))
    (OUT / 'zvalue.json').write_text(json.dumps(dict(meta=meta, z=out), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'신축 비교 단지 {len(cs)}곳 (세대수 확인 {sum(1 for c in cs if c["hh"])}, 300세대+ {sum(1 for c in cs if (c["hh"] or 0) >= 300)}) · β={beta:.3f} (단지 {nb}곳) → 구역 {len(out)}/{len(zs)}곳 · 조건별 {dict(tc)} (9=비교 단지 부족)', flush=True)
    vs = sorted(v['v84'] for v in out.values())
    if vs: print(f"  84㎡ 중위 {vs[len(vs) // 2] / 1e4:.1f}억 (10% {vs[len(vs) // 10] / 1e4:.1f}억 ~ 90% {vs[len(vs) * 9 // 10] / 1e4:.1f}억)", flush=True)


if __name__ == '__main__':
    main()
