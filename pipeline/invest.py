"""투자 계산용 구역별 기초 숫자 (계산 자체는 지도에서 가정값을 바꿔 가며 함)
  - 매수 대상: 재개발·가로주택 등 → 구역 안 연립·다세대(빌라) 매매 / 아파트 재건축 → 구역 안 아파트 매매. 거래 한 건씩, 가장 최근 것이 기본
  - 대지지분: 빌라는 그 거래의 대지권 면적(landAr), 아파트는 단지 필지 면적 ÷ 세대수 × 전용 비율
  - 공시지가: 그 거래 필지의 현재 개별공시지가
  - 전세: 같은 건물·같은 전용(±3㎡)의 가장 최근 전세(월세 0)
  - 남은 기간: 서울 정비사업의 단계별 날짜로 단계 사이 중위 기간을 구해 현재 단계부터 착공까지 + 착공→입주 3.5년
  python -m pipeline.invest → site/data/zinvest.json"""
import os, re, json, math, statistics
from collections import defaultdict
from datetime import date
from shapely.geometry import shape, Point
from shapely import STRtree
from .common import RAW, OUT
from .redev import Locator, DATES
from .rules import SMALL, is_apt
from .features import circle, DEFAULT_AREA

ORDER = ['zd', 'cm', 'jo', 'sa', 'gc', 'ij', 'cs']  # 구역지정 → 추진위 → 조합 → 사업시행 → 관리처분 → 이주 → 착공
STAGE_KEY = {0: 'zd', 1: 'cm', 2: 'jo', 3: 'jo', 4: 'sa', 5: 'gc', 6: 'ij', 7: 'cs'}  # 지도 단계(si) → 마지막으로 지난 날짜
BUILD_Y, PRE_Y = 3.5, 2.5  # 착공→입주, 후보(신통 등)→구역지정
NEW_APT = date.today().year - 15  # 재개발 구역 안 아파트는 이보다 오래된 것만 매수 대상으로 봄
SMALL_Y = {-1: 10.0, 0: 9.0, 1: 8.5, 2: 6.5, 3: 5.0, 4: 4.0, 7: 2.0}  # 가로주택 등 남은 기간 가정 (조합설립 전후 → 입주). 2026-12 서울플랜+ 기준 조합설립 추진중 462곳이 중위 4.3년, 조합설립 123곳이 2.8년째 그 단계에 있음


def stage_gaps():
    """단계 사이 중위 기간(년): 서울 정비사업 통계의 단계별 최초 일자"""
    rows = json.loads((RAW / 'redev_seoul.json').read_text(encoding='utf-8')) if (RAW / 'redev_seoul.json').exists() else []
    y = lambda s: int(s[:4]) + (int(s[5:7]) - 1) / 12 if s and len(s) >= 7 else None
    gaps = defaultdict(list)
    for r in rows:
        ds = [(k, y(r.get(DATES[k]) or '')) for k in ORDER]
        ds = [(k, v) for k, v in ds if v]
        for (a, va), (b, vb) in zip(ds, ds[1:]):
            if 0 <= vb - va < 25: gaps[(a, b)].append(vb - va)
    med = {k: statistics.median(v) for k, v in gaps.items() if len(v) >= 5}
    step = {}  # 바로 다음 단계까지 (중간이 비면 건너뛴 쌍으로)
    for a, b in zip(ORDER, ORDER[1:]): step[a] = med.get((a, b), 1.0)
    # 각 단계 → 착공: 실제로 착공까지 간 구역에서 직접 잰 중위 (이웃 단계 중위를 이어 붙이면 표본이 달라 과대)
    to_cs = defaultdict(list)
    for r in rows:
        c = y(r.get(DATES['cs']) or '')
        if not c: continue
        for k in ORDER[:-1]:
            v = y(r.get(DATES[k]) or '')
            if v and 0 <= c - v < 30: to_cs[k].append(c - v)
    rem = {k: statistics.median(v) for k, v in to_cs.items() if len(v) >= 5}
    prev = None  # 뒤 단계가 앞 단계보다 오래 남을 수는 없음 (추진위 날짜가 구역지정보다 앞선 옛 구역 등 표본 차이)
    for k in ORDER[:-1]:
        if k in rem:
            if prev is not None: rem[k] = min(rem[k], prev)
            prev = rem[k]
    return step, rem, {f'{a}→{b}': round(v, 1) for (a, b), v in med.items()}, {k: (round(v, 1), len(to_cs[k])) for k, v in rem.items()}


NEXT = {'zd': 'jo', 'cm': 'jo', 'jo': 'sa', 'sa': 'gc', 'gc': 'cs'}  # 다음 큰 고비


def km_left(v, t0):
    """[(기간, 다음 단계로 갔나)] 중 t0년을 버틴 구역이 앞으로 더 걸리는 시간의 중위 (카플란-마이어). 표본 15곳 미만이거나 절반이 안 넘어갔으면 None"""
    w = sorted((t - t0, e) for t, e in v if t >= t0); s, n = 1.0, len(w)
    if n < 15: return None
    for t, e in w:
        if e:
            s *= 1 - 1 / n
            if s <= .5: return t
        n -= 1
    return None


def elapsed_adj(rows, now=None, since=2014):
    """그 단계에 머문 햇수 → 남은 기간을 얼마나 줄이거나 늘릴지 {단계: [0년째, 1년째, …]}
    2026-12-27 서울 통계: 조합설립은 3년까지 줄다가 4년을 넘기면 다시 늘고(막힌 곳), 관리처분은 지난 만큼 줄어듦. 준공된 구역은 통계에서 빠져 2014년 이후 들어온 구역만 봄"""
    now = now or date.today().year + (date.today().month - 1) / 12
    y = lambda s: int(s[:4]) + (int(s[5:7]) - 1) / 12 if s and len(s) >= 7 and s[:4].isdigit() else None
    out = {}
    for a, b in NEXT.items():
        v = []
        for r in rows:
            x, z = y(r.get(DATES[a]) or ''), y(r.get(DATES[b]) or '')
            if x and x >= since and (z or now) >= x and (z or a == 'zd' and not y(r.get(DATES['cm']) or '') or a != 'zd'): v.append(((z or now) - x, bool(z)))
        L = [km_left(v, t) for t in range(9)]
        if L[0] is None: continue
        o, last = [], 0.0
        for x in L: last = last if x is None else max(-4.0, min(4.0, x - L[0])); o.append(round(last, 1))
        out[a] = o
    return out


def spent(p, k):
    d = str(p.get(k) or '')
    return max((date.today() - date(int(d[:4]), int(d[5:7]), 1)).days / 365.25, 0) if re.fullmatch(r'\d{4}-\d\d.*', d) else None


def remain_years(p, step, rem=None, adj=None):
    si = p.get('si', -1)
    if p.get('c') in SMALL + ('모아타운',): return SMALL_Y.get(si, 4.0)
    if si >= 8: return 0
    if p.get('c') == '도심복합':
        # 2021년에 시작해 첫 착공(인천 제물포역)이 2026년 말 예정이고, 그해 지구지정된 곳의 사업승인이 4년 넘게 걸림 → 후보지·예정지구는 정부 착공 목표(선정 4년 뒤)를 쓰지 않음
        ds = p.get('ds') or 0
        if si >= 6: w = 1
        elif p.get('cp') and ds >= 2: w = max(p['cp'] - date.today().year, 1) + .5
        else: w = {0: 6.5, 1: 6, 2: 5, 3: 2.5}.get(ds, 2)
        return round(w + BUILD_Y, 1)
    k = STAGE_KEY.get(si)
    yrs = 0 if k else 1.0 if re.search('심의|공람|의견|제안', p.get('rb') or '') else PRE_Y  # 구역 지정 전 재건축은 주민공람까지 왔으면 1년
    k0 = k or 'zd'
    if rem and k0 in rem:
        q = rem[k0]  # 그 단계 → 착공 직접 중위
        if si == 3 and rem.get('sa'): q = rem['sa'] + min((q - rem['sa']) / 2, 2)  # 건축·통합심의까지 마침 → 조합설립~사업시행 사이의 절반이 남았다고 봄 (가정)
        elif adj and k in adj and spent(p, k) is not None:
            t, o = min(spent(p, k), 8), adj[k]; i = int(t); q += o[i] + (o[min(i + 1, 8)] - o[i]) * (t - i)
        yrs += max(q, .5)
    else:
        for a in ORDER[ORDER.index(k0):-1]: yrs += step[a]
    return round(yrs + BUILD_Y, 1)


def trades(kind, months=24):
    t = date.today()
    ym0 = (t.year - months // 12) * 100 + t.month
    for p in (RAW / kind).glob('*/*.json'):
        if int(p.stem) < ym0: continue
        for r in json.loads(p.read_text(encoding='utf-8')):
            if not r.get('cdealType'): r['_ym'] = int(p.stem); r['_sgg'] = p.parent.name; yield p.parent.name, r


def odd(T, apt):
    """거래 목록 T에서 평당가(지금 시세)가 구역 중간값의 절반 미만·2.5배 초과인 거래 번호 (지분·특수관계 거래, 반지하 등으로 짐작) → 기본 계산에서 뺌"""
    unit = lambda t: t[14] / t[3] if apt else t[14] / t[4] if t[4] else None
    v = [u for u in map(unit, T) if u]
    if len(v) < 5: return []
    m = statistics.median(v)
    return [j for j, t in enumerate(T) if unit(t) and not .5 <= unit(t) / m <= 2.5]


def typical(T, apt, least=3):
    """구역의 '대표 매물': 거래 한 건은 층·면적·급매에 따라 흔들리므로 중간값으로 만든 가상의 한 채. T와 같은 모양 (이름 '대표', 층 자리에 거래 수)
    값 = 평당가 중간값(빌라는 대지, 아파트는 전용) × 면적 중간값. 전세·공시가격·구역 밖 시세는 매매가 대비 비율의 중간값으로"""
    T = [t for t in T if t[3] and (apt or t[4])]
    if len(T) < least: return None
    med = lambda v: statistics.median(v) if len(v) else None
    k = 3 if apt else 4
    size = med([t[k] for t in T])
    pr = round(med([t[14] / t[k] for t in T]) * size / 100) * 100

    def part(c, base=14, n=3):
        v = [t[c] / t[base] for t in T if t[c] and t[base]]
        return round(med(v) * pr / 100) * 100 if len(v) >= n else None
    la, gj, by, hy = med([t[4] for t in T if t[4]]), med([t[5] for t in T if t[5]]), med([t[11] for t in T if t[11]]), [t[13] for t in T if t[13]]
    hp = part(12)
    return [T[0][0], 0, pr, round(med([t[3] for t in T]), 1), round(la, 1) if la else None, round(gj) if gj else None, len(T), '대표', part(8), T[0][0], 0,
            int(by) if by else None, hp, max(hy) if hp and hy else None, pr, T[0][15], part(16)]


def outside_price(src, polys, now, num, radius=1000, years=7, dex=20, skip=False):
    """→ f(점, 전용, 준공연도) = 구역 밖에 있는 비슷한 소형 단지 아파트의 전용 ㎡당 지금 시세 (만원, 단지별 중위의 중위, 3개 단지 이상일 때만)
    재개발 감정평가는 개발이익을 빼려고 구역 밖 거래사례와 비교하므로, 재개발 구역 안 아파트의 감정가 추정에 씀 (구역 안 실거래에는 프리미엄이 섞여 있음)
    빌라에도 같은 방식으로 씀: 사업이 멈췄을 때 되팔 값 (건물별 중위의 중위, 3개 건물 이상). skip=True면 같은 지번은 빼고 봄 (검증용)"""
    if not src: return lambda *a: None
    pts = [pt for pt, _, _ in src]
    zt = STRtree(list(polys.values()))
    inside = set(zt.query(pts, predicate='within')[0].tolist())
    cnt = defaultdict(int)
    for _, r, pnu in src: cnt[pnu] += 1
    L = [(pt, pnu, num(r['excluUseAr']), num(r.get('buildYear')), num(r['dealAmount']) * now(r['_sgg'], r['_ym']) / num(r['excluUseAr']))
         for k, (pt, r, pnu) in enumerate(src) if k not in inside and cnt[pnu] <= 25 and num(r['excluUseAr'])]
    if not L: return lambda *a: None
    tree = STRtree([x[0] for x in L])

    def f(pt, ex, by, own=None):
        U = defaultdict(list)
        for j in tree.query(pt.buffer(radius / 1e5), predicate='contains'):
            _, pnu, e, y, u = L[j]
            if skip and pnu == own: continue
            if abs(y - by) <= years and abs(e - ex) <= dex: U[pnu].append(u)
        return statistics.median(statistics.median(v) for v in U.values()) if len(U) >= 3 else None
    return f


def check_out(src, polys, now, num, n=4000):
    """구역 밖 빌라로 검증: 그 지번을 빼고 주변만으로 본 값 vs 실제 거래가 (CHECK_OUT=1)"""
    import random
    pts = [x[0] for x in src]
    inside = set(STRtree(list(polys.values())).query(pts, predicate='within')[0].tolist())
    L = [x for k, x in enumerate(src) if k not in inside and num(x[1]['excluUseAr'])]
    random.Random(1).shuffle(L)
    for rad in (400, 700, 1000):
        for dex in (8, 12, 20):
            f = outside_price(src, polys, now, num, radius=rad, dex=dex, skip=True)
            e = []
            for pt, r, pnu in L[:n]:
                a = num(r['excluUseAr']); u = f(pt, a, num(r.get('buildYear')), pnu)
                if u: e.append(u * a / (num(r['dealAmount']) * now(r['_sgg'], r['_ym'])) - 1)
            print(f'반경 {rad} 전용±{dex}: 덮는 비율 {len(e) / n:.0%} 편향 {statistics.median(e):+.1%} 중위 오차 {statistics.median(map(abs, e)):.1%}', flush=True)


def villa_want():
    """빌라 매물을 모을 법정동 목록 → site/data/villa_want.json (집 PC의 급매 봇이 읽음)
    관리처분 전 재개발 구역이 걸친 동만. {법정동 10자리: {n 이름, z [구역 이름], b [서, 남, 동, 북] 구역들을 감싼 네모, p 1 = 재개발·역세권·도심복합이 있는 동(먼저), 2 = 가로주택·모아타운만}}"""
    from shapely.geometry import shape
    if not (OUT / 'dongs.geojson').exists() or not (OUT / 'zonepoly.geojson').exists(): return
    P = [f['properties'] for f in json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']]
    D = [(f['properties'], shape(f['geometry']).buffer(0)) for f in json.loads((OUT / 'dongs.geojson').read_text(encoding='utf-8'))['features']]
    tr, W = STRtree([g for _, g in D]), {}
    for f in json.loads((OUT / 'zonepoly.geojson').read_text(encoding='utf-8'))['features']:
        p = P[f['properties']['zi']] if f['properties'].get('zi') is not None else None
        if not p or (p.get('si') or 0) >= 5 or '재건축' in (p.get('t') or ''): continue
        g = shape(f['geometry']).buffer(0)
        for k in tr.query(g, predicate='intersects'):
            if D[k][1].intersection(g).area < g.area * .1: continue
            w = W.setdefault(D[k][0]['c'], dict(n=D[k][0]['n'], p=2, z=[], b=[999, 999, -999, -999]))
            w['z'].append(p['n']); b = g.bounds
            if p.get('c') not in ('가로주택', '소규모재건축', '소규모재개발', '자율주택', '모아타운'): w['p'] = 1
            w['b'] = [round(x, 5) for x in (min(w['b'][0], b[0]), min(w['b'][1], b[1]), max(w['b'][2], b[2]), max(w['b'][3], b[3]))]
    (OUT / 'villa_want.json').write_text(json.dumps(dict(sorted(W.items(), key=lambda x: x[1]['p'])), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f'빌라 매물을 모을 동 {len(W)}곳 (먼저 {sum(w["p"] == 1 for w in W.values())}곳, 구역 {sum(len(w["z"]) for w in W.values())}곳)', flush=True)


def sorted_first(zs):
    """공시가격을 먼저 받을 순서: 도심복합·역세권 장기전세 → 고시 있는 구역 → 이른 단계의 재개발 → 나머지. (구역 번호는 그대로)"""
    k = lambda t: (t[1]['properties'].get('c') not in ('도심복합', '역세권장기전세'), 'of' not in t[1]['properties'], t[1]['properties'].get('c') in SMALL, t[1]['properties'].get('si', -1))
    return sorted(enumerate(zs), key=k)


def main():
    from .gongsi import load, match
    from .index import build
    now = dict(villa=build('rh'), apt=build('rtms'))  # 오래된 거래 → 지금 시세 배율
    loc = Locator()
    gu = {p10[:5]: g for (g, _), p10 in loc.dong.items()}
    props = {}
    def prop(pnu):  # 필지 속성 (공시지가 등)
        p10 = pnu[:10]
        if p10 not in props:
            f = OUT / 'p' / f'{p10}.json'
            props[p10] = {p['p']: p for p in json.loads(f.read_text(encoding='utf-8'))} if f.exists() else {}
        return props[p10].get(pnu)
    where = {}
    def place(sgg, umd, jb):  # (구 코드, 동, 지번) → (좌표, pnu)
        k = (sgg, umd, jb)
        if k not in where:
            g = gu.get(sgg)
            _, p10, san, bun, ji = loc.split(g, f'{umd} {jb}')
            xy, _ = loc.find(g, f'{umd} {jb}')
            where[k] = (xy, f'{p10}{"2" if san else "1"}{bun:04d}{ji:04d}' if p10 and bun is not None else None)
        return where[k]
    num = lambda v: float(str(v or "").replace(",", "") or 0)
    src = defaultdict(list)  # 종류별 [(좌표, 행, pnu)]
    for kind in ('rh', 'rtms', 'rhrent', 'aptrent', 'silv'):
        for sgg, r in trades(kind, 36 if kind in ('rh', 'rtms') else 24):  # 매매는 시점수정을 하므로 3년까지
            xy, pnu = place(sgg, r.get('umdNm', ''), r.get('jibun', ''))
            if xy: src[kind].append((Point(xy), r, pnu))  # 좌표는 필지 대표점
    print('최근 실거래(매매 36개월·전세 24개월) 위치 찾음:', {k: len(v) for k, v in src.items()}, flush=True)
    zs = json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']
    polys, rough = {}, set()  # rough: 경계가 추정 원이거나 의심되는 구역 → 구역 밖 거래가 섞일 수 있음
    for f in json.loads((OUT / 'zonepoly.geojson').read_text(encoding='utf-8'))['features']:
        q = f['properties']
        if 'zi' in q:
            polys.setdefault(q['zi'], shape(f['geometry']))
            if any(q.get(k) for k in ('approx', 'sus', 'cut')) or q.get('fs') in ('제한', '촉진'): rough.add(q['zi'])
    step, rem, gaps, rem_log = stage_gaps()
    adj = elapsed_adj(json.loads((RAW / 'redev_seoul.json').read_text(encoding='utf-8'))) if (RAW / 'redev_seoul.json').exists() else {}
    print('머문 햇수(0~8년)별 남은 기간 조정:', adj, flush=True)
    med = lambda v: round(statistics.median(v)) if v else None
    out, want, silv = {}, {}, defaultdict(lambda: defaultdict(list))
    old = []
    trees = {k: STRtree([pt for pt, _, _ in v]) for k, v in src.items() if v}
    outside = outside_price(src['rtms'], polys, now['apt'], num)
    outvilla = outside_price(src['rh'], polys, now['villa'], num, radius=700, dex=12)
    if os.environ.get('CHECK_OUT'): return check_out(src['rh'], polys, now['villa'], num)
    for i, f in enumerate(sorted_first(zs)):
        i, f = f
        p = f['properties']
        g = polys.get(i) or circle(*f['geometry']['coordinates'], DEFAULT_AREA)  # 경계도 면적도 모르면 정비구역 중위 면적(3ha) 원
        apt = is_apt(p)
        box_ = lambda kind: [src[kind][k] for k in trees[kind].query(g, predicate='contains')] if kind in trees else []
        for _, r, _ in box_('silv'):  # 이 구역에 지어지는 새 아파트의 입주권·분양권 실거래 (완공 후 가치와 비교용)
            e = num(r['excluUseAr']); u = 59 if 56 <= e <= 62 else 84 if 81 <= e <= 86 else 0
            if u: silv[str(i)][u].append((r['_ym'], num(r['dealAmount'])))
        if p.get('si', -1) >= 7 or p.get('c') in ('역세권활성화', '역세권안심주택'): continue
        when = lambda r: (r['_ym'], int(r.get('dealDay') or 0))

        def rows(kind, rk):
            """구역 안 매매(최근 순, 40건까지) → 거래 행. 전세는 같은 건물 → 구역 안 같은 전용"""
            sale = sorted(((r, pnu, pt) for pt, r, pnu in box_(kind)), key=lambda t: when(t[0]), reverse=True)
            if kind == 'rtms' and not apt: sale = [t for t in sale if num(t[0].get('buildYear')) <= NEW_APT]  # 재개발 구역 안 새 아파트는 존치·옛 구역이라 살 대상이 아님
            rent = [(r, pnu) for _, r, pnu in box_(rk) if not num(r.get('monthlyRent')) and num(r.get('deposit'))]
            rent.sort(key=lambda t: when(t[0]), reverse=True)
            exs, T = defaultdict(list), []
            for r, pnu, _ in sale: exs[pnu].append(num(r['excluUseAr']))
            zla = round(g.area * 111320 * math.cos(math.radians(g.centroid.y)) * 110540 * 0.75 / p['eh'], 1) if apt and (p.get('eh') or 0) >= 50 else None
            for r, pnu, pt in sale[:40]:
                q, e = prop(pnu) or {} if pnu else {}, num(r['excluUseAr'])
                if kind == 'rtms':  # 아파트 실거래엔 대지지분이 없음 → 그 단지 필지 면적 ÷ 세대수(건축물대장) × (이 집 전용 ÷ 단지 거래 전용 중위)
                    u = max(q.get('hh') or 0, q.get('ho') or 0)
                    la = q['ar'] / u * e / statistics.median(exs[pnu]) if q.get('ar') and u >= 20 else zla
                else: la = num(r.get('landAr')) or None
                if la is not None and not 5 <= la <= 200: la = None  # 말이 안 되는 값은 버림
                js = next(((rr, 1) for rr, pp in rent if pp == pnu and abs(num(rr['excluUseAr']) - e) <= 3), None) \
                    or next(((rr, 0) for rr, _ in rent if abs(num(rr['excluUseAr']) - e) <= 3), None)
                up = now['apt' if kind == 'rtms' else 'villa'](r['_sgg'], r['_ym'])
                hp = match(load(pnu), e, r.get('floor')) if pnu else None  # 공동주택 공시가격 (pipeline/gongsi.py)
                if pnu and len(T) < 12: want.setdefault(pnu, len(want))
                ra = kind == 'rtms' and not apt
                oc = outside(pt, e, num(r.get('buildYear'))) if ra and len(T) < 12 else outvilla(pt, e, num(r.get('buildYear'))) if kind == 'rh' and len(T) < 40 else None
                T.append([r['_ym'], int(r.get('dealDay') or 0), num(r['dealAmount']), e, round(la, 1) if la else None, q.get('gj'), r.get('floor') or '',
                          (r.get('aptNm') or r.get('mhouseNm') or '').strip(), num(js[0]['deposit']) if js else None, js[0]['_ym'] if js else None, js[1] if js else None,
                          int(num(r.get('buildYear'))) or None, *(hp or (None, None)), round(num(r['dealAmount']) * up / 100) * 100, int(ra), round(oc * e / 100) * 100 if oc else None])
            return T, len(sale), len(rent)
        G = [rows('rtms', 'aptrent')] if apt else [rows('rh', 'rhrent'), rows('rtms', 'aptrent')]
        T, x, reps = [], [], []
        ry = int(p['ry']) if str(p.get('ry') or '').isdigit() else 9999
        for R, _, _ in G:
            if not R: continue
            od = odd(R, R[0][15] or apt)
            rp = typical([t for j, t in enumerate(R) if j not in od and not (not apt and t[11] and t[11] >= ry)], R[0][15] or apt)
            if rp: reps.append(rp)
            keep = 12 if not R[0][15] else 8
            x += [len(T) + j for j in od if j < keep]; T += R[:keep]
        if not T: continue
        x = [j + len(reps) for j in x]; T = reps + T  # 맨 앞이 대표 매물 (지도의 기본 선택)
        ok = 1  # 고시된 조합원 분양가가 1년 넘은 값이면 그 뒤 아파트값이 오른 만큼 올려 봄 (자양4동A: 2025년 7월 고시 14.0억)
        if p.get('of', {}).get('d') and any(p['of'].get(k) for k in ('s59', 's84')):
            ym = int(p['of']['d'][:7].replace('-', ''))
            if (date.today().year - ym // 100) * 12 + date.today().month - ym % 100 >= 12: ok = round(min(max(now['apt'](next((q[:5] for _, _, q in box_('rtms') if q), None), ym), 1), 1.4), 3); old.append((p['n'][:12], ym, ok))
        t0 = T[0] if reps else T[next((j for j in range(len(T)) if j not in x), 0)]
        out[str(i)] = dict(k='apt' if apt else 'villa', n=sum(c for _, c, _ in G), nj=sum(c for _, _, c in G), yr=remain_years(p, step, rem, adj), ap=int(i in rough or i not in polys),
                           pr=t0[14], ex=t0[3], la=t0[4], gj=t0[5], js=t0[8], by=t0[11], hp=t0[12], at=t0[15], oc=t0[16], of=p.get('of'), **(dict(ofk=ok) if ok > 1 else {}), kh=stage_k(p), t=T, nr=len(reps), cx=sorted({(pnu[:10], (r.get('aptNm') or '').strip(), int(num(r.get('buildYear')))) for _, r, pnu in box_('rtms') if pnu and r.get('aptNm')}), **(dict(x=x) if x else {}))
    villa_want()
    (OUT / 'gongsi_want.json').write_text(json.dumps(list(want)), encoding='utf-8')  # PC(collect.bat)가 이 목록을 보고 공시가격을 받음
    out = {k: out[k] for k in sorted(out, key=int)}
    print('오래된 고시 분양가를 지금 시세로 올림:', old, flush=True)
    print(f"공시가격이 붙은 거래 {sum(bool(t[12]) for o in out.values() for t in o['t'])} / 거래 {sum(len(o['t']) for o in out.values())} (지번 {len(want)}곳)", flush=True)
    for k in ('villa', 'apt'):
        v = sorted(t[2] / t[12] for o in out.values() if o['k'] == k for t in o['t'][o['nr']:] if t[12])
        if v: print(f'  {k} 실거래가 ÷ 공시가격: 중위 {v[len(v) // 2]:.2f}배 (10% {v[len(v) // 10]:.2f} ~ 90% {v[len(v) * 9 // 10]:.2f}, {len(v)}건)', flush=True)
    cf = OUT / 'cands.geojson'
    if cf.exists() and src['rh']:  # 구역 밖 후보 블록: 최근 36개월(지금 시세로 환산) 빌라 대지 평당 매매가 중위 (신축 제외: 준공 10년 이내)
        cs, tree = json.loads(cf.read_text(encoding='utf-8')), STRtree([pt for pt, _, _ in src['rh']])
        for c in cs['features']:
            v = []
            for k in tree.query(shape(c['geometry']), predicate='contains'):
                r = src['rh'][k][1]
                la = num(r.get('landAr'))
                if 5 <= la <= 200 and date.today().year - int(num(r.get('buildYear')) or 0) > 10: v.append(num(r['dealAmount']) * now['villa'](r['_sgg'], r['_ym']) / (la / 3.3058))
            if len(v) >= 3: c['properties'].update(pl=round(statistics.median(v)), pn=len(v))
        cf.write_text(json.dumps(cs, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    sv = {i: {u: [len(v), round(statistics.median(a for _, a in sorted(v)[-10:]) / 100) * 100, max(y for y, _ in v)] for u, v in d.items()} for i, d in silv.items()}  # 최근 10건 중위
    meta = dict(asof=str(date.today()), gaps=gaps, to_cs={k: v for k, (v, _) in rem_log.items()}, build_y=BUILD_Y, pre_y=PRE_Y,
                note='매수는 구역 안(경계 없으면 면적 기준 원) 최근 36개월 매매를 최근 순으로(t: [연월, 일, 금액, 전용, 대지지분, 공시지가, 층, 이름, 전세, 전세 연월, 같은 건물 여부, 준공연도, 공시가격, 공시연도, 지금 시세로 환산한 금액, 재개발 구역 안 아파트면 1, 구역 밖 비슷한 아파트로 본 이 집 값]). 앞쪽 nr개는 대표 매물(중간값으로 만든 가상의 한 채, 층 자리는 거래 수). 멈췄을 때 값도 16번 칸(빌라는 구역 밖 비슷한 빌라 시세). 전세는 같은 건물·전용 ±3㎡ 가장 최근(없으면 구역 안 ±3㎡)')
    (OUT / 'zinvest.json').write_text(json.dumps(dict(meta=meta, z=out, sv=sv), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f"투자 기초 숫자 {len(out)}곳 (빌라 {sum(v['k'] == 'villa' for v in out.values())} · 아파트 {sum(v['k'] == 'apt' for v in out.values())} · 대표 매물로 계산 {sum(v['nr'] > 0 for v in out.values())} · 재개발 구역 안 아파트 거래 있음 {sum(any(t[15] for t in v['t']) for v in out.values())} · 입주권·분양권 거래 {len(sv)}곳 · 전세 있음 {sum(1 for v in out.values() if v['js'])})", flush=True)
    print('  단계 사이 중위 기간(년):', gaps, flush=True)
    print('  단계 → 착공 중위(년, 구역 수):', rem_log, flush=True)
    sanity(out, zs)


# 지도 기본 가정과 같게. 정비계획 고시문(data/notices.json)의 종전자산 추정 방식:
#   토지 = 공시지가 × 보정률(2.0~2.4) + 건물 / 빌라 = 공동주택 공시가격 × 보정률(1.65~2.5) / 재건축 아파트 = 시세 (공시가격이면 × 1.46)
LAND, KH, KHA, RATIO, MEMA, BLD = 2.1, 1.8, 1.46, 100, 71, 220  # MEMA: 재건축 조합원분양가/주변 신축 시세 %
SALE = {59: (31900, .385), 84: (47000, .391)}  # 재개발 조합원 분양가 = 고정값 + 시세 × 기울기 (고시 46곳, 지도의 MS와 같게)


def stage_k(p):
    """빌라 감정가 ÷ 지금 공시가격. 감정은 개발이익을 빼는데 공시가격은 사업이 진행될수록 기대가 붙어 오르므로 배율이 내려감.
    2026-12-27 중개사가 설명에 적은 실제 감정가·프리미엄 24건: 사업시행인가 뒤 재개발 6구역 중위 1.1, 조합설립 1구역 1.5, 추진위 1구역 1.6, 가로주택 1.2·1.9. 초기는 2026년 고시 2곳(1.95·2.0)보다 조금 박하게"""
    si, of = p.get('si', -1), p.get('of') or {}
    if si <= 0: return min(of['kh'], 2.0) if of.get('kh') and of.get('py', 0) >= 2025 else KH  # 고시 배율은 그해 공시가격에 곱하는 값이라 오래된 것은 안 씀
    if p.get('c') in SMALL: return 1.6 if si == 1 else 1.5
    return {1: 1.6, 2: 1.4, 3: 1.25}.get(si, 1.1)


NEW_AGE, NEW_K = 5, .8  # 준공 5년 안쪽 빌라: 구역 밖 시세가 공시가격의 1.48배로 오래된 빌라(1.8~1.9배)보다 낮음 (2026-12-27, 747건). 자양4동A 2022년 빌라의 실제 권리가액도 공시가격 이하


def appraise(b):
    """종전자산 추정 (만원). 빌라는 감정평가도 거래사례와 비교하므로 실거래가보다 높게는 안 봄"""
    if b['k'] == 'apt': return b['pr']
    of = b.get('of') or {}
    if b.get('at'):  # 재개발 구역 안 아파트: 공시가격 × 보정률과 구역 밖 비슷한 아파트 시세 중 낮은 쪽 (실거래가 이하)
        v = [x for x in (b['hp'] * of.get('kh', KHA) if b.get('hp') else None, b.get('oc')) if x]
        return min(v + [b['pr']]) if v else None
    if b.get('hp'): a = b['hp'] * b.get('kh', KH) * (NEW_K if b.get('by') and date.today().year - b['by'] <= NEW_AGE else 1)
    elif b.get('la') and b.get('gj'):
        age = date.today().year - b['by'] if b.get('by') else 40
        a = b['la'] * b['gj'] * of.get('kl', LAND) / 1e4 + b['ex'] * 1.25 * BLD * max(0.1, 1 - age / 50)
    else: return None
    return min(a, b['pr'])


def irr(cf):
    """[(연, 금액)] → 연 수익률. 부호가 안 바뀌면 None (지도 index.html irr()와 같은 계산)"""
    if not (any(c < 0 for _, c in cf) and any(c > 0 for _, c in cf)): return None
    f = lambda r: sum(c / (1 + r) ** t for t, c in cf)
    lo, hi = -0.9, 3.0
    if f(lo) <= 0 or f(hi) >= 0: return None
    for _ in range(60):
        m = (lo + hi) / 2
        lo, hi = (m, hi) if f(m) > 0 else (lo, m)
    return (lo + hi) / 2


def tax(pr):
    """취득세 (1주택 기준, 만원)"""
    return pr * (.011 if pr <= 6e4 else .022 if pr <= 9e4 else .033)


GR = .02  # 집값·공사비 연 상승률 (지도 기본 가정과 같게)


def flows(pr, js, share, val, yr, g=0):
    """돈이 나가고 들어오는 시점: 매수(전세 끼면 차액, 취득세 포함) → 이주(입주 4년 전)에 전세금 반환 → 분담금 계약 10%(착공)·중도 60%·잔금 30%(입주) → 입주 때 신축 시세. 분담금·시세는 해마다 g씩 오름, 전세금은 그대로"""
    up, a, b = (lambda t: (1 + g) ** t), max(yr - 3.5, 0), max(yr - 1.75, 0)
    return [(0, -(pr - (js or 0)) - tax(pr)), (max(yr - 4, 0), -(js or 0)), (a, -share * .1 * up(a)), (b, -share * .6 * up(b)), (yr, (val - share * .3) * up(yr))]


def calc(b, v, u=84):
    """지도(site/index.html invest())와 같은 계산 — 로그 점검용
    권리가액 = appraise() × 비례율(고시된 추정비례율 우선)
    조합원분양가 = 고시된 값, 없으면 같은 평형 주변 신축 시세 로 어림 / 총투자금 = 프리미엄 + 조합원분양가 + 취득세 / 안전마진 = 신축 시세 − 총투자금"""
    a = appraise(b) if b.get('pr') and v else None
    if a is None: return None
    of = b.get('of') or {}
    right = a * of.get('r', RATIO) / 100
    if b['k'] == 'villa' and not b.get('at'): right = min(right, b['pr'])
    val = v.get(f'v{u}') or v['v84']
    nv = val / v.get('sm', 1); c, k = SALE[u]
    sale = of.get(f's{u}') or (nv * MEMA / 100 * (1.1 if u == 84 else 1) if b['k'] == 'apt' else min(c + nv * k, nv * .95))
    total = b['pr'] - right + sale + tax(b['pr'])
    yr = max(b.get('yr') or 5, 1)
    return dict(prem=b['pr'] - right, right=right, init=b['pr'] - b['js'] if b.get('js') else None, total=total,
                gain=val - total, ann=irr(flows(b['pr'], b.get('js'), sale - right, val, yr, GR)), yr=yr)


def sanity(out, zs):
    """기본 가정으로 계산해 분포·이상치 출력 (지도 숫자가 말이 되는지 확인용)"""
    vf = OUT / 'zvalue.json'
    if not vf.exists(): return
    zv = json.loads(vf.read_text(encoding='utf-8'))['z']
    R = {i: calc(b, zv.get(i)) for i, b in out.items()}
    R = {i: r for i, r in R.items() if r}
    q = lambda xs: (lambda s: f'중위 {s[len(s) // 2] / 1e4:.2f}억 (10% {s[len(s) // 10] / 1e4:.2f} ~ 90% {s[len(s) * 9 // 10] / 1e4:.2f})')(sorted(xs)) if xs else '-'
    print(f'  [점검] 계산 가능 {len(R)}/{len(out)}곳 (대지지분·공시지가 없음 {len(out) - len(R)})', flush=True)
    for k in ('pr', 'js'):
        print(f'    {k}: {q([b[k] for b in out.values() if b.get(k)])}', flush=True)
    for k in ('right', 'prem', 'init', 'total', 'gain'):
        print(f'    {k}: {q([r[k] for r in R.values() if r[k] is not None])}', flush=True)
    an = sorted(r['ann'] for r in R.values() if r['ann'] is not None)
    if an: print(f"    연수익: 중위 {an[len(an) // 2]:.1%} (10% {an[len(an) // 10]:.1%} ~ 90% {an[len(an) * 9 // 10]:.1%})", flush=True)
    print(f"    이상치: 프리미엄<0 {sum(r['prem'] < 0 for r in R.values())} · 갭<0 {sum(1 for r in R.values() if r['init'] is not None and r['init'] < 0)} · "
          f"대지지분>200㎡ {sum(1 for b in out.values() if (b.get('la') or 0) > 200)} · 대지지분<5㎡ {sum(1 for b in out.values() if b.get('la') and b['la'] < 5)}", flush=True)
    nm = lambda i: f"{zs[int(i)]['properties'].get('n')}({zs[int(i)]['properties'].get('s', '')})"
    for lab, key, rev in (('연수익 상위(매수 제한 제외)', 'ann', True), ('프리미엄 음수', 'prem', False)):
        L = sorted((i for i in R if R[i][key] is not None and not zs[int(i)]['properties'].get('bx')), key=lambda i: R[i][key], reverse=rev)[:8]
        print(f'    {lab}: ' + ' | '.join(f"{nm(i)} 매수{out[i]['pr'] / 1e4:.1f}억 지분{out[i]['la']}㎡ 공시{out[i]['gj']} 권리{R[i]['right'] / 1e4:.1f}억 "
                                         f"완공{zv[i]['v84'] / 1e4:.1f}억 총{R[i]['total'] / 1e4:.1f}억 연{R[i]['ann'] or 0:.1%} {R[i]['yr']}년" for i in L), flush=True)


if __name__ == '__main__':
    main()
