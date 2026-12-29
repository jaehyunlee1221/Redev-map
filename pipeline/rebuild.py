"""구역 지정 전 재건축 아파트 + 재건축 사업성(비례율) 추정
  - add(feats, loc): 서울시 '신속통합기획 재건축 선정구역' 목록(매번 새로 받고, 못 받으면 data/seed/rebuild.json)에서 아직 구역 지정이 안 된 단지를 지도에 넣음.
    서울플랜+에는 유형이 '신속통합기획'으로만 적혀 재개발(빌라)로 다루던 단지도 재건축으로 바로잡음
  - main(): 재건축 구역마다 zfeas.json {구역: [비례율, 현재 용적률, 새 용적률, 지금 세대, 새 세대, 세대당 대지㎡, 세대당 종전가, 공급㎡/세대, 용도지역, 추정 표시]}
    비례율 = (분양 수입 − 사업비) ÷ 종전자산. 수입: 조합원분은 새 아파트 시세의 71%(MEMA), 일반분양 80%, 임대는 공급㎡당 330만원.
    사업비: 연면적(용적률 연면적 × 1.54, 승인된 곳은 실제 값) × ㎡당 290만원(평당 약 960만원) × 1.3. 종전자산: 지금 매매가 × 전용면적 합
    2026-12-27 고시와 견줌: 명일 고덕현대 101 → 102, 유원제일2차 98 → 94, 은마 83 → 77, 성산시영 100 → 66, 압구정3 54 → 95. 고시 재건축이 모두 101% 이하라 100에서 자름
  python -m pipeline.rebuild"""
import json, re, statistics
from collections import defaultdict
from shapely.geometry import shape
from shapely import STRtree
from .common import RAW, OUT, SEED, rd

FAR = [('제1종일반', 200), ('제2종일반', 250), ('제3종일반', 300), ('준주거', 400), ('일반상업', 600), ('준공업', 300)]  # 재건축 법적상한 용적률 (준주거·상업·준공업은 흔한 계획값)
RENT = .118   # 임대 비율: 서울 재건축 126곳 중위
COST, UNDER, ETC, GEN, RENT_P = 290, 1.54, 1.3, .80, 330  # 공사비 평당 약 960만원: 2026년 하반기 서울 입찰 오금현대 962·목동13 980·목동4 1,010·마천1 931만원. 총연면적 배율 1.54: 주택인허가대장에 승인된 재건축 41곳 중위(1.42~1.63)
CEIL, TOP, CAP_MAX = 9000 / 3.3058, 13000 / 3.3058, 86  # 상한제 지역 분양가 천장(평당 9천만원), 이보다 비싼 새 아파트(평당 1.3억)는 공사비 1.25배(평당 약 1,110만원: 압구정 1,120~1,280만원), 상한제 지역에서 고시·보도된 비례율은 모두 86% 이하라 거기서 자름
CAPPED, CAP_K = ('강남구', '서초구', '송파구', '용산구'), .77  # 분양가상한제 지역: 시세보다 훨씬 싸게 분양 → 고시 4곳(은마·잠실5·대치쌍용2·압구정3)에 맞춰 분양 수입을 0.77배로
num = lambda s: float(re.sub(r'[^\d.]', '', str(s or '')) or 0)


def plan(page):
    """재건축 선정구역 표 → [(구, 이름, 면적, 계획세대, 단계, 고시일)]"""
    from .cleanup import txt
    out = []
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
        td = [txt(t) for t in re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)]
        if len(td) >= 8 and td[0].isdigit() and re.fullmatch(r'[가-힣]{1,3}구', td[2]): out.append((td[2], td[3], num(td[4]) or None, int(num(td[5])) or None, td[6], td[7]))
    return out


key = lambda gu, n: gu + re.sub(r'\s|아파트', '', n)


def rows():
    S = json.loads((SEED / 'rebuild.json').read_text(encoding='utf-8'))['z']; L, new = [], []
    try:
        import requests
        r = requests.get('https://cleanup.seoul.go.kr/cleanup/view/publicIntgrPlanSttn2.do', timeout=40, headers={'User-Agent': 'Mozilla/5.0 (Redev-map; https://github.com/jaehyunlee1221/Redev-map)'})
        r.raise_for_status(); r.encoding = 'utf-8'; L = plan(r.text)
    except Exception as e: print(f'재건축 선정구역 받기 실패: {type(e).__name__} {str(e)[:80]}', flush=True)
    if len(L) >= 80:
        T = {key(g, n): (ba, pu, st) for g, n, ba, pu, st, _ in L}; have = {key(s['gu'], s['n']) for s in S}
        for s in S:
            t = T.get(key(s['gu'], s['n']))
            if t: s.update(ba=t[0] or s['ba'], pu=t[1] or s['pu'], s=t[2])
        new = [f'{g} {n} ({st})' for g, n, _, _, st, _ in L if key(g, n) not in have and '고시' not in st and not re.search('인가|통합심의|통심|조합', st)]
    print(f'재건축 선정구역 {len(L)}곳 받음 · 목록에 새로 생긴 지정 전 단지 {len(new)}곳 {new}', flush=True)
    return [s for s in S if s.get('a') and '고시' not in s['s']]


def add(feats, loc):
    def bun(gu, a):
        _, p10, san, b, j = loc.split(gu, a)
        return (p10, san, b) if p10 and b else None
    by, fix, out, lost = defaultdict(list), [], [], []
    for f in feats:
        p = f['properties']
        if p.get('c') in (None, '신통기획', '정비사업') and p.get('a'):
            k = bun(p.get('gu'), p['a'].replace(p.get('gu') or '-', ''))
            if k: by[k].append(p)
    for s in rows():
        k = bun(s['gu'], s['a']); st = s['s'] if s['s'] != '자문' else '자문중'
        tag = dict(rb=st, **({'pu': s['pu']} if s.get('pu') else {}))
        old = by.get(k) or []
        if old:
            for p in old:
                if p.get('si', -1) < 0:
                    p.update({'t': '공동주택재건축', **{x: v for x, v in tag.items() if x == 'rb' or not p.get(x)}}); fix.append(p['n'])
                    if s.get('ba') and not p.get('ba'): p['ba'] = s['ba']
            continue
        xy, how = loc.find(s['gu'], s['a'].split(',')[0])
        if not xy: lost.append(s['n']); continue
        out.append(dict(type='Feature', geometry=dict(type='Point', coordinates=list(xy)), properties=dict(
            n=s['n'], gu=s['gu'], c='신통기획' if '안전진단' not in st and '수립' not in st else '정비사업', t='공동주택재건축', s=f'지정 전 ({st})', si=-1, a=s['a'], loc=how, **({'ba': s['ba']} if s.get('ba') else {}), **tag)))
    print(f'구역 지정 전 재건축 단지: 새로 넣음 {len(out)}곳 · 재개발로 다루던 것 바로잡음 {len(fix)}곳 {fix} · 위치 못 찾음 {lost}', flush=True)
    return out


def unit(la):
    """새 단지의 용적률 연면적/세대(㎡). 세대당 대지(la)가 좁은 단지일수록 작은 집을 지음: 서울 재건축 123곳을 대지 순으로 8묶음 낸 중위값"""
    X = ((30, 80), (41, 99), (51, 115), (60, 126), (77, 133), (92, 140), (128, 149))
    if la <= X[0][0]: return X[0][1]
    for (a, p), (b, q) in zip(X, X[1:]):
        if la <= b: return p + (q - p) * (la - a) / (b - a)
    return X[-1][1]


def feas(ba, far, f0, n, pu, pr, v59, v84, ppm_old, k=1, mema=71, under=UNDER):
    """→ (비례율 %, 세대당 종전가, 세대당 공급㎡)"""
    g = ba * far / 100 * .97; sup = g / pu; ppm = (v84 / 112 + v59 / 79) / 2
    rs = min(sup, 70); fl = g - pr * rs; mf = min(n * fl / max(pu - pr, 1), fl)
    u, g_ = k * ppm * mema / 100, k * ppm * GEN; hi = ppm > TOP
    if k < 1: u, g_ = min(u, CEIL), min(g_, CEIL)
    rev = mf * u + (fl - mf) * g_ + pr * rs * RENT_P
    cost = ba * far / 100 * under * COST * (1.25 if hi else 1) * ETC; val = ba * f0 / 100 * .8 * ppm_old
    return (rev - cost) / val * 100, val / n, sup


def lost(a, ba):
    """대장에 동이 빠져 용적률·세대수가 적게 잡힌 단지 (창동주공4: 406~410동만 있음). 10층이 넘는데 용적률 100% 미만이거나 동 번호가 1/4 넘게 비면"""
    if a['far'] / ba < 1 and a['hf'] / max(a['n'], 1) >= 10: return True
    for s in a['d'].values():
        for c in {x // 100 for x in s}:
            q = [x % 100 for x in s if x // 100 == c]
            if len(q) >= 3 and len(q) < (max(q) if c else max(q) - min(q) + 1) * .75: return True  # 세 자리면 01호부터, 한두 자리면 차수를 이어 매긴 곳이 있어 첫 동부터
    return False


def main():
    from .rules import is_apt
    from .features import m_per_deg
    Z = [f['properties'] for f in json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']]
    P = {f['properties']['zi']: shape(f['geometry']) for f in json.loads((OUT / 'zonepoly.geojson').read_text(encoding='utf-8'))['features'] if f['properties'].get('zi') is not None}
    V, I = (json.loads((OUT / f).read_text(encoding='utf-8'))['z'] for f in ('zvalue.json', 'zinvest.json'))
    R = [i for i, p in enumerate(Z) if i in P and is_apt(p) and p.get('si', -1) < 7]
    tree, A = STRtree([P[i] for i in R]), defaultdict(lambda: dict(m2=0, far=0, n=0, hf=0, d=defaultdict(set), z=defaultdict(float)))
    for sgg, p10 in dongs():
        ps = rd(sgg, f'{p10}_parcels.json') or []
        ps = list(ps.values()) if isinstance(ps, dict) else ps
        G = [(f['properties'].get('pnu') or f['properties'].get('PNU'), shape(f['geometry'])) for f in ps]
        hit = [(k, g, j) for k, g in G if not g.is_empty for j in tree.query(g.representative_point(), predicate='intersects')]
        if not hit: continue
        B = defaultdict(list)
        for b in rd(sgg, f'{p10}_bldgs.json') or []: B[f"{b['sigunguCd']}{b['bjdongCd']}{'2' if str(b['platGbCd']) == '1' else '1'}{int(b['bun'] or 0):04d}{int(b['ji'] or 0):04d}"].append(b)
        zs = [(shape(z['geometry']), z['properties'].get('uname') or '') for z in rd(sgg, f'{p10}_zones.json') or []]
        zt = STRtree([z for z, _ in zs]) if zs else None
        for k, g, j in hit:
            a = A[R[j]]; mx, my = m_per_deg(g.centroid.y); m = g.area * mx * my; a['m2'] += m
            for b in B.get(k, []):
                h = int(num(b.get('hhldCnt'))); a['hf'] += h * num(b.get('grndFlrCnt'))
                if h and (w := re.fullmatch(r'제?(\d+)동?', (b.get('dongNm') or '').strip())): a['d'][k].add(int(w.group(1)))
                a['far'] += num(b.get('vlRatEstmTotArea')) or num(b.get('totArea')) * .85; a['n'] += int(num(b.get('hhldCnt')))
            if zt is not None:
                for q in zt.query(g.representative_point(), predicate='intersects'): a['z'][zs[q][1]] += m
    out, skip, bad = {}, defaultdict(int), []
    hgn, kos = 0, {}  # kos {구역: 고시의 세대당 종전가(지금 시세로 환산) ÷ 우리 종전가}
    for i in R:
        p, a, v, b = Z[i], A.get(i), V.get(str(i)), I.get(str(i))
        if not a or not v or not v.get('v84') or not v.get('v59') or not b or b.get('k') != 'apt' or not b.get('ex'): skip['시세·거래 없음'] += 1; continue
        ba = p.get('ba') or a['m2']; n = p.get('eh') or a['n']
        if not n or not a['far'] or not .8 <= a['m2'] / ba <= 1.25 or (p.get('eh') and not .85 <= a['n'] / p['eh'] <= 1.15): skip['경계·세대수 안 맞음'] += 1; bad.append((p['n'], p.get('eh'), a['n'], round(a['m2']), p.get('ba'))) if p.get('rb') else None; continue
        if a['far'] / ba > 3.3 or (p.get('rb') and p.get('pu') and n > p['pu'] * 1.12): skip['경계·세대수 안 맞음'] += 1; bad.append((p['n'], n, p.get('pu'), round(a['far'] / ba * 100))); continue  # 옆 단지가 섞였거나 면적이 틀림
        if not p.get('eh') and lost(a, ba): skip['건축물대장에 빠진 동 있음'] += 1; bad.append((p['n'], n, {k[10:]: sorted(v) for k, v in a['d'].items()})); continue
        zn = max(a['z'], key=a['z'].get) if a['z'] else ''
        far = p.get('pf') if (p.get('pf') or 0) > 100 else next((f for k, f in FAR if k in zn), 300)
        pu = p.get('pu') or p.get('bh') or round(ba * far / 100 / unit(ba / max(n, 1))); pr = p.get('pr') if p.get('pr') is not None else round(pu * RENT)
        f0 = a['far'] / ba * 100
        real = p.get('hg') and p.get('pf') and p['hg'] / (ba * far / 100); under = min(max(real, 1.2), 1.95) if real and 1 < real < 2.3 else UNDER; hgn += under != UNDER  # 인허가대장에 승인된 총연면적이 있으면 그것으로
        r, val, sup = feas(ba, far, f0, n, pu, pr, v['v59'], v['v84'], b['pr'] / b['ex'], CAP_K if p.get('gu') in CAPPED else 1, under=under)
        o = p.get('of') or {}
        if o.get('old') and o.get('r') and val: kos[str(i)] = round(min(max(o['old'] * 1e4 / n * b.get('ofk', 1) / val, .5), 1.1), 3)
        out[str(i)] = [round(min(max(r, 30), CAP_MAX if p.get('gu') in CAPPED else 100)), round(f0), round(far), n, pu, round(ba / n, 1), round(val / 100) * 100, round(sup), zn, int(not p.get('pf')) + 2 * int(not (p.get('pu') or p.get('bh'))), round(r)]
    (OUT / 'zfeas.json').write_text(json.dumps(dict(z=out, o=kos), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    if kos: print(f'  고시 종전가 ÷ 지금 시세 {len(kos)}곳 중위 {statistics.median(kos.values()):.2f}: {sorted((v, Z[int(k)]["n"][:10]) for k, v in kos.items())[:6]}', flush=True)
    rs = sorted(x[10] for x in out.values()); pre = [(x[10], Z[int(i)]['n']) for i, x in out.items() if Z[int(i)].get('si', -1) < 0]
    print(f'  승인된 연면적으로 공사비를 계산한 곳 {hgn}', flush=True)
    print(f"재건축 사업성 {len(out)}/{len(R)}곳 (못 한 까닭 {dict(skip)}) · 비례율 추정 중위 {rs[len(rs) // 2] if rs else None}", flush=True)
    print('  지정 전인데 못 한 곳:', bad, flush=True)
    G = [(x[10] - Z[int(i)]['of']['r'], Z[int(i)]['n'][:10], Z[int(i)]['of']['r'], x[10]) for i, x in out.items() if (Z[int(i)].get('of') or {}).get('r')]
    if G: print(f'  고시와 견줌 {len(G)}곳: 차이 중위 {statistics.median(g[0] for g in G):.0f}%p, 크기 중위 {statistics.median(abs(g[0]) for g in G):.0f}%p, 10%p 안 {sum(abs(g[0]) <= 10 for g in G)}곳', flush=True)
    print(f'  지정 전 {len(pre)}곳 높은 순: {sorted(pre, reverse=True)[:12]} … 낮은 순: {sorted(pre)[:12]}', flush=True)


def dongs():
    for d in sorted({x.name for r in (RAW, SEED) for x in r.glob('[0-9]*') if x.is_dir()}):
        for f in rd(d, 'dongs.json') or []: yield d, f['properties']['emd_cd'] + '00'


if __name__ == '__main__':
    main()
