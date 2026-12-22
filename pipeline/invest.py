"""투자 계산용 구역별 기초 숫자 (계산 자체는 지도에서 가정값을 바꿔 가며 함)
  - 매수 대상: 재개발·가로주택 등 → 구역 안 연립·다세대(빌라) 매매 / 아파트 재건축 → 구역 안 아파트 매매. 거래 한 건씩, 가장 최근 것이 기본
  - 대지지분: 빌라는 그 거래의 대지권 면적(landAr), 아파트는 단지 필지 면적 ÷ 세대수 × 전용 비율
  - 공시지가: 그 거래 필지의 현재 개별공시지가
  - 전세: 같은 건물·같은 전용(±3㎡)의 가장 최근 전세(월세 0)
  - 남은 기간: 서울 정비사업의 단계별 날짜로 단계 사이 중위 기간을 구해 현재 단계부터 착공까지 + 착공→입주 3.5년
  python -m pipeline.invest → site/data/zinvest.json"""
import json, math, statistics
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


def remain_years(p, step, rem=None):
    si = p.get('si', -1)
    if p.get('c') in SMALL: return SMALL_Y.get(si, 4.0)
    if si >= 8: return 0
    if p.get('c') == '도심복합':  # 정부·LH가 밝힌 착공 목표 (없으면 단계로 가정). 지금까지는 목표보다 늦어지는 편
        return round((max(p['cp'] - date.today().year, 0) if p.get('cp') else 1 if si >= 6 else 6 if p.get('ds') == 0 else 5 if p.get('ds') == 1 else 4) + BUILD_Y, 1)
    k = STAGE_KEY.get(si)
    yrs = PRE_Y if k is None else 0
    k0 = k or 'zd'
    if rem and k0 in rem: yrs += rem[k0]  # 그 단계 → 착공 직접 중위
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


def odd(T, apt, every):
    """거래 목록 T에서 평당가가 구역 중간값의 절반 미만·2.5배 초과인 거래 번호 (지분·특수관계 거래, 반지하 등으로 짐작) → 기본 선택에서 뺌. every=구역 전체 거래의 평당가"""
    if len(every) < 5: return []
    m = statistics.median(every)
    pr = lambda t: t[14] if len(t) > 14 else t[2]
    unit = lambda t: pr(t) / t[3] if apt else pr(t) / t[4] if t[4] else None
    return [j for j, t in enumerate(T) if unit(t) and not .5 <= unit(t) / m <= 2.5]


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
    for kind in ('rh', 'rtms', 'rhrent', 'aptrent'):
        for sgg, r in trades(kind, 36 if kind in ('rh', 'rtms') else 24):  # 매매는 시점수정을 하므로 3년까지
            xy, pnu = place(sgg, r.get('umdNm', ''), r.get('jibun', ''))
            if xy: src[kind].append((Point(xy), r, pnu))
    print('최근 실거래(매매 36개월·전세 24개월) 위치 찾음:', {k: len(v) for k, v in src.items()}, flush=True)
    zs = json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']
    polys, rough = {}, set()  # rough: 경계가 추정 원이거나 의심되는 구역 → 구역 밖 거래가 섞일 수 있음
    for f in json.loads((OUT / 'zonepoly.geojson').read_text(encoding='utf-8'))['features']:
        q = f['properties']
        if 'zi' in q:
            polys.setdefault(q['zi'], shape(f['geometry']))
            if any(q.get(k) for k in ('approx', 'sus', 'cut')) or q.get('fs') in ('제한', '촉진'): rough.add(q['zi'])
    step, rem, gaps, rem_log = stage_gaps()
    med = lambda v: round(statistics.median(v)) if v else None
    out, want = {}, {}
    for i, f in enumerate(sorted_first(zs)):
        i, f = f
        p = f['properties']
        if p.get('si', -1) >= 7 or p.get('c') in ('모아타운', '역세권활성화', '역세권안심주택'): continue
        g = polys.get(i) or circle(*f['geometry']['coordinates'], DEFAULT_AREA)  # 경계도 면적도 모르면 정비구역 중위 면적(3ha) 원
        apt = is_apt(p)
        when = lambda r: (r['_ym'], int(r.get('dealDay') or 0))
        buy = sorted(((r, pnu) for pt, r, pnu in src['rtms' if apt else 'rh'] if g.contains(pt)), key=lambda t: when(t[0]), reverse=True)
        if not buy: continue
        rent = [(r, pnu) for pt, r, pnu in src['aptrent' if apt else 'rhrent'] if g.contains(pt) and not num(r.get('monthlyRent')) and num(r.get('deposit'))]
        rent.sort(key=lambda t: when(t[0]), reverse=True)
        if apt:  # 아파트 실거래엔 대지지분이 없음 → 그 단지 필지 면적 ÷ 세대수(건축물대장) × (이 집 전용 ÷ 단지 거래 전용 중위)
            exs = defaultdict(list)
            for r, pnu in buy: exs[pnu].append(num(r['excluUseAr']))
            zla = round(g.area * 111320 * math.cos(math.radians(g.centroid.y)) * 110540 * 0.75 / p['eh'], 1) if (p.get('eh') or 0) >= 50 else None
        T = []
        for r, pnu in buy[:12]:  # 가장 최근 거래부터
            q = prop(pnu) or {}
            e = num(r['excluUseAr'])
            if apt:
                u = max(q.get('hh') or 0, q.get('ho') or 0)
                la = q['ar'] / u * e / statistics.median(exs[pnu]) if q.get('ar') and u >= 20 else zla
            else: la = num(r.get('landAr')) or None
            if la is not None and not 5 <= la <= 200: la = None  # 말이 안 되는 값은 버림
            # 전세: 같은 건물(지번)·전용 ±3㎡ 가장 최근 → 없으면 구역 안 전용 ±3㎡ 가장 최근
            js = next(((rr, 1) for rr, pp in rent if pp == pnu and abs(num(rr['excluUseAr']) - e) <= 3), None) \
                or next(((rr, 0) for rr, _ in rent if abs(num(rr['excluUseAr']) - e) <= 3), None)
            up = now['apt' if apt else 'villa'](r['_sgg'], r['_ym'])
            hp = match(load(pnu), e, r.get('floor')) if pnu else None  # 공동주택 공시가격 (pipeline/gongsi.py)
            if pnu: want.setdefault(pnu, len(want))
            T.append([r['_ym'], int(r.get('dealDay') or 0), num(r['dealAmount']), e, round(la, 1) if la else None, q.get('gj'), r.get('floor') or '',
                      (r.get('aptNm') or r.get('mhouseNm') or '').strip(), num(js[0]['deposit']) if js else None, js[0]['_ym'] if js else None, js[1] if js else None,
                      int(num(r.get('buildYear'))) or None, *(hp or (None, None)), round(num(r['dealAmount']) * up / 100) * 100])
        every = [num(r['dealAmount']) * now['apt' if apt else 'villa'](r['_sgg'], r['_ym']) / d for r, _ in buy if (d := num(r['excluUseAr']) if apt else num(r.get('landAr'))) and (apt or 5 <= d <= 200)]
        x = odd(T, apt, every)
        t0 = T[next((j for j in range(len(T)) if j not in x), 0)]
        out[str(i)] = dict(k='apt' if apt else 'villa', n=len(buy), nj=len(rent), yr=remain_years(p, step, rem), ap=int(i in rough or i not in polys),
                           pr=t0[14], ex=t0[3], la=t0[4], gj=t0[5], js=t0[8], by=t0[11], hp=t0[12], of=p.get('of'), t=T, **(dict(x=x) if x else {}))
    (OUT / 'gongsi_want.json').write_text(json.dumps(list(want)), encoding='utf-8')  # PC(collect.bat)가 이 목록을 보고 공시가격을 받음
    out = {k: out[k] for k in sorted(out, key=int)}
    print(f"공시가격이 붙은 거래 {sum(bool(t[12]) for o in out.values() for t in o['t'])} / 거래 {sum(len(o['t']) for o in out.values())} (지번 {len(want)}곳)", flush=True)
    for k in ('villa', 'apt'):
        v = sorted(t[2] / t[12] for o in out.values() if o['k'] == k for t in o['t'] if t[12])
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
    meta = dict(asof=str(date.today()), gaps=gaps, to_cs={k: v for k, (v, _) in rem_log.items()}, build_y=BUILD_Y, pre_y=PRE_Y,
                note='매수는 구역 안(경계 없으면 면적 기준 원) 최근 36개월 매매를 최근 순으로(t: [연월, 일, 금액, 전용, 대지지분, 공시지가, 층, 이름, 전세, 전세 연월, 같은 건물 여부, 준공연도, 공시가격, 공시연도, 지금 시세로 환산한 금액]). 전세는 같은 건물·전용 ±3㎡ 가장 최근(없으면 구역 안 ±3㎡)')
    (OUT / 'zinvest.json').write_text(json.dumps(dict(meta=meta, z=out), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f"투자 기초 숫자 {len(out)}곳 (빌라 {sum(v['k'] == 'villa' for v in out.values())} · 아파트 {sum(v['k'] == 'apt' for v in out.values())} · 전세 있음 {sum(1 for v in out.values() if v['js'])})", flush=True)
    print('  단계 사이 중위 기간(년):', gaps, flush=True)
    print('  단계 → 착공 중위(년, 구역 수):', rem_log, flush=True)
    sanity(out, zs)


# 지도 기본 가정과 같게. 정비계획 고시문(data/notices.json)의 종전자산 추정 방식:
#   토지 = 공시지가 × 보정률(2.0~2.4) + 건물 / 빌라 = 공동주택 공시가격 × 보정률(1.65~2.5) / 재건축 아파트 = 시세 (공시가격이면 × 1.46)
LAND, KH, KHA, RATIO, MEM, MEMA, BLD = 2.1, 2.0, 1.46, 100, 60, 73, 220  # MEM·MEMA: 조합원분양가/주변 신축 시세 % (재개발·재건축)


def appraise(b):
    """종전자산 추정 (만원). 빌라는 감정평가도 거래사례와 비교하므로 실거래가보다 높게는 안 봄"""
    if b['k'] == 'apt': return b['pr']
    of = b.get('of') or {}
    if b.get('hp'): a = b['hp'] * of.get('kh', KH)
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


def flows(pr, js, share, val, yr):
    """돈이 나가고 들어오는 시점: 매수(전세 끼면 차액, 취득세 포함) → 이주(입주 4년 전)에 전세금 반환 → 분담금 계약 10%(착공)·중도 60%·잔금 30%(입주) → 입주 때 신축 시세"""
    return [(0, -(pr - (js or 0)) - tax(pr)), (max(yr - 4, 0), -(js or 0)), (max(yr - 3.5, 0), -share * .1), (max(yr - 1.75, 0), -share * .6), (yr, val - share * .3)]


def calc(b, v, u=84):
    """지도(site/index.html invest())와 같은 계산 — 로그 점검용
    권리가액 = appraise() × 비례율(고시된 추정비례율 우선)
    조합원분양가 = 고시된 값, 없으면 같은 평형 주변 신축 시세 × MEM / 총투자금 = 프리미엄 + 조합원분양가 + 취득세 / 안전마진 = 신축 시세 − 총투자금"""
    a = appraise(b) if b.get('pr') and v else None
    if a is None: return None
    of = b.get('of') or {}
    right = a * of.get('r', RATIO) / 100
    val = v.get(f'v{u}') or v['v84']
    sale = of.get(f's{u}') or val / v.get('sm', 1) * (MEMA if b['k'] == 'apt' else MEM) / 100
    total = b['pr'] - right + sale + tax(b['pr'])
    yr = max(b.get('yr') or 5, 1)
    return dict(prem=b['pr'] - right, right=right, init=b['pr'] - b['js'] if b.get('js') else None, total=total,
                gain=val - total, ann=irr(flows(b['pr'], b.get('js'), sale - right, val, yr)), yr=yr)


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
