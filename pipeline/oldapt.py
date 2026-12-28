"""정비구역 목록에 없는 오래된 아파트(준공 25년 이상, 150세대 이상)의 재건축·리모델링 사업성을 나란히 어림 → oldapt.json
  - 재건축: rebuild.feas()와 같은 식 (대지·지금 용적률·용도지역 상한·주변 새 아파트 시세). 아직 아무 절차도 없는 단지라 시간은 길게 봄
  - 리모델링: 골조를 두고 넓힘. 새 연면적 = 지금 × GROW(용적률이 높을수록 작게), 늘릴 수 있는 세대는 법 상한 15%
    공사비 단가는 재건축과 같고 지하·기타 비용은 작게. 더샵둔촌포레(498→572세대, 평당 669만원) 분담금 총액 약 1,300억을 넣어 맞는지 확인 (check)
    끝난 뒤 값 = 같은 자리 새 아파트 × RM_K (완공된 리모델링 단지 실거래 ÷ 우리가 본 새 아파트 시세)
  value.main()이 끝날 때 불러 씀 (새 아파트 시세 계산을 그대로 이어받음)"""
import json, math, re, statistics
from collections import defaultdict
from datetime import date
from shapely.geometry import shape, Point
from shapely.ops import unary_union
from shapely import STRtree
from .common import OUT, RAW, SEED, rd
from . import gosi, hsrgst
from .metrics import num, pnu_of
from .rebuild import FAR, RENT, unit, GEN, CAPPED, CAP_K, CEIL, CAP_MAX, dongs, feas

AGE, MIN_HH, RM_AGE, RB_AGE = 25, 150, 15, 30
RM_K, EL = .87, .65          # 리모델링 단지 값 ÷ 새 아파트 (아래 check에서 확인), 평형 탄력성 (잠실더샵루벤 84→107㎡: 21.2→24.6억)
RM_COST, RM_UNDER, RM_ETC, NET = 270, 1.6, 1.05, .72  # 총연면적 배율: 인허가대장에 허가 난 리모델링 10곳이 예전 가정(1.35)보다 7~25%(중위 18%) 컸음. 이 값으로 공사비를 내면 2026년 계약 3건(이수신동아4 5,264억·문래현대5차 1,709억·마포한강삼성 2,810억)의 1.06·1.05·0.90배. 기타 비용 1.05: 실제 연면적을 넣고 청담건영 5.7억·이촌현대 3~6억에 맞춤(예전 1.2는 작게 잡은 연면적을 메우던 값)
RM_CAP = .5                  # 일반분양 수입은 사업비의 절반까지만: 더샵둔촌포레 45%, 이촌현대(이촌르엘) 약 51%
YR_RB, YR_RM = 18, 10        # 아직 시작 안 한 단지의 완공까지 햇수 (재건축: 안전진단·구역지정부터, 리모델링: 조합설립부터)
GROW = ((250, 1.50, .15), (300, 1.50, .14), (9999, 1.40, .09))  # 지금 용적률 → (연면적 배율, 늘리는 세대 비율). 배율: 자양우성1차 225→350%(1.56), 문래현대5차 291→456%(1.57), 더샵둔촌포레 174→243%(1.40). 세대: 목동한신청구 +15%, 목동우성2차 +14%, 이촌강촌 +11%, 청담건영·목동우성 +9%
HAN = lambda s: re.sub(r'단지$|차$', '', re.sub(r'\(.*?\)|아파트|\s|제(?=\d)', '', s or ''))


def remodel(ba, f0, n, e, v84, k=1, cost=None, f1=None, n1=None, gfa=None):
    """→ (세대당 분담금, 끝난 뒤 전용㎡, 끝난 뒤 값, 늘어난 세대) 만원. e = 지금 평균 전용㎡"""
    g, add = next((g, a) for f, g, a in GROW if f0 < f)
    if f1: g = f1 / f0           # 계획이 알려진 단지는 그 용적률·세대수로
    area, m = ba * f0 / 100 * g, (n1 - n if n1 else round(n * add))                      # 끝난 뒤 용적률 연면적, 일반분양
    if gfa: area = max(gfa / RM_UNDER, ba * f0 / 100 * 1.1)  # 허가받은 총연면적
    w = 112 / 84 * min(84, max(e, 45))   # 일반분양 한 채의 공급면적: 지금 집 크기만 하게 (소형 단지에 84㎡를 넣으면 수입이 부풂)
    e2 = min((area - m * w) * NET / n, e * (1.4 if e < 85 else 1.3))  # 법 상한: 전용 85㎡ 미만 40%, 이상 30%
    ppm = v84 / 112
    total = (gfa or area * RM_UNDER) * (cost or RM_COST) * RM_ETC
    sale = min(m * w * min(ppm * GEN * k, CEIL if k < 1 else 9e9), total * RM_CAP)
    share = (total - sale) / n
    return share, e2, v84 * RM_K * (e2 / 84) ** EL, m


def merge(B, P, O={}, tn={}):
    """같은 동 안에서 이름과 준공연도가 같은 필지를 한 단지로 → [(pnu 목록, 이름, 연도, 세대, 용적률 연면적, 대장 용적률)]
    한 단지 땅이 여러 필지면 토지대장이 대표 지번(dp)을 적어둠 → 건물 없는 딸린 필지까지 넣음. 같은 이름의 임대동 땅(소유자가 구청·공사뿐)은 뺌"""
    res = {k: [b for b in L if int(num(b.get('hhldCnt'))) >= 10 and num(b.get('grndFlrCnt')) >= 5 and '공동주택' in (b.get('mainPurpsCdNm') or '')] for k, L in B.items() if k in P}
    year = lambda H: min(int(num(str(b.get('useAprDay') or '')[:4]) or 9999) for b in H)
    own = {k: v for k, v in O.items() if isinstance(v, dict)}; rep = lambda k: own.get(k, {}).get('dp') or k
    kids = defaultdict(list)
    for k, v in own.items():
        if k in P and not v.get('pub') and v.get('jm') in (None, '대'): kids[rep(k)].append(k)  # 구·시유지 도로·공원은 재건축 대지가 아님
    hn = lambda H: sum(int(num(b.get('hhldCnt'))) for b in H)
    G, at = [], {}
    for k, H in res.items():
        if not H: continue
        nm = statistics.mode([HAN(b.get('bldNm')) or '?' for b in H]); y = year(H)
        g = at.get((rep(k), y))
        if g is None and nm != '?':  # 이름·연도가 같아도 거래 단지명이 다르거나(상계주공1·3·11단지…) 100m 넘게 떨어져 있으면 다른 단지
            t = tn.get(k, set())
            g = next((h for h in G if h[1:3] == [nm, y] and (t & h[3] if t and h[3] else min(hn(H), h[4]) < 150) and (not hasattr(P[k], 'distance') or min(P[k].distance(P[x]) for x in h[0]) < .001)), None)
        if g is None: g = [set(), nm, y, set(), 0]; G.append(g)
        g[0] |= {k, *kids.get(rep(k), [])}; g[3] |= tn.get(k, set()); g[4] += hn(H); at[(rep(k), y)] = g
    out, seen = [], set()
    for ks, nm, y, *_ in G:
        ks = {k for k in ks if k not in seen and (not res.get(k) or abs(year(res[k]) - y) <= 3)}
        hh = {k: sum(int(num(b.get('hhldCnt'))) for b in res[k]) for k in ks if res.get(k)}
        lease = {k for k, h in hh.items() if k in own and rep(k) == k and (own[k].get('pub') or own[k].get('ol', h) < h * .3 or own[k].get('ot') == '법인')}
        if lease and set(hh) - lease: ks -= lease
        L = [b for k in ks for b in B.get(k, [])]; H = [b for k in ks for b in res.get(k) or []]
        if not H: continue
        seen |= ks
        out.append((sorted(ks), nm, y, sum(int(num(b.get('hhldCnt'))) for b in H), sum(num(b.get('vlRatEstmTotArea')) or num(b.get('totArea')) * .85 for b in L), max(num(b.get('vlRat')) for b in H)))
    return out


ZONED = ('UDT100', 'UDT000', 'UDT999', 'UDR100', 'UDR999', 'UQP110')  # 필지별 토지이용계획의 정비구역·재개발구역·아파트지구
LUN = dict(UDT100='정비구역', UDT000='정비구역', UDT999='정비구역', UDR100='재개발구역', UDR999='재개발구역', UQP110='아파트지구', UQP130='리모델링지구', UQQ900='개발행위허가제한지역', UDK200='소규모주택정비 관리지역')


def key(s):
    """단지 이름 비교용. 차수는 어디 있든 끝으로: '가락(1차)쌍용'·'가락쌍용1차' → '가락쌍용1', '목동2차우성' → '목동우성2'"""
    s = re.sub(r'\s|아파트|제(?=\d)', '', s or ''); m = re.search(r'(\d+)(?:차|단지)', s)
    if m: s = s[:m.start()] + s[m.end():]
    return re.sub(r'\(.*?\)|[()]', '', s) + (m.group(1) if m else '')


def official(G, gu, dong, raw, jib=()):
    """구청 공고(gosi.load) 가운데 이 단지 것 → (공고 이름들, status). jib=None(한 지번에 여러 단지, 예: 사당동 105 우성·극동·신동아)이면 이름으로만. 공고 본문에 지번이 있으면 그 지번으로 붙이고(같은 동 다른 지번이면 이름이 같아도 뺌),
    없으면 동·구 이름을 붙이거나 '1차'를 뺀 이름까지 맞춰 봄. 그래도 없으면 '이수신동아4단지'처럼 뒤가 같은 것(차수까지 있는 이름만)"""
    b = re.sub(r'(\d*가?동|동\d+가)$', '', dong); b = b if len(b) > 1 else dong; K = {key(x) for x in raw}; M = G.get(gu, {})
    N = K | {b + x for x in K} | {x + b for x in K}; N |= {x[:-1] for x in N if re.search(r'\D1$', x)}; N |= {gu[:-1] + x for x in K if len(x) >= 4}
    AD = {n: {a for r in L if len(r) > 4 and jib is not None for a in r[4].get('ad', [])} for n, L in M.items()}; at = [n for n in M if AD[n] & set(jib or ())]
    free = [n for n in M if n not in at and not any(re.match(re.escape(dong) + r'\d', a) for a in AD[n])]
    hit = at + [n for n in free if key(n) in N and len(key(n)) > 2] or [n for n in free if any(len(x) >= 4 and re.search(r'\D\d$', x) and key(n).endswith(x) for x in K)]
    return hit, gosi.status([r for n in hit for r in M[n]]) if hit else None


def merge_status(sd, gs, url):
    """언론·정보몽땅 상황(sd)과 구청 공고(gs)를 합침. 공고가 근거이고, 언론이 더 최근이면 언론 내용을 앞에 두고 공고를 덧붙임"""
    m = gs[4]; more = ', '.join(x for x in (f"첫 인가 {m['ok'][:7]}" if m.get('ok') and m['ok'][:7] < gs[2][:7] else '', f"조합원 {m['mb']:,}명" if m.get('mb') else '', f"동의율 {m['ag']:.0f}%" if m.get('ag') else '') if x)
    t = f"{gs[0]}({gs[2]}{', ' + more if more else ''})"
    if not sd: return [t, gs[1], gs[2][:7], url, 1]
    if sd[4] or (gs[2][:7] > (sd[2] or '') and gs[1] != sd[1]): return [t, gs[1], gs[2][:7], url, 1]
    return [f"{sd[0]} / 구청 공고: {t}", sd[1], max(sd[2], gs[2][:7]), url, 1]


def split(H, T):
    """한 지번에 다른 단지가 같이 있으면(사당동 105 우성·극동·신동아, 돈암동 609-1 한진·한신) 건물 이름별로 나눔 → [(이름, 세대 비율, 연면적 비율, 거래)]. 땅은 연면적 비율로 나눈다고 봄"""
    G = defaultdict(lambda: [0, 0.0])
    for b in H:
        q = re.sub(r'\d+동?$', '', HAN(b.get('bldNm'))); G[q][0] += int(num(b.get('hhldCnt'))); G[q][1] += num(b.get('vlRatEstmTotArea')) or num(b.get('totArea')) * .85
    out = []
    for q, (n, a) in G.items():
        w = [t for t in T if q and (q in HAN(t['n']) or re.sub(r'\d+$', '', HAN(t['n'])) in q or (len(q) > 3 and q[-2:] in t['n']))]
        if n < 100 or not w: return []
        out.append((q, n, a, w))
    ids = [{t['n'] for t in w} for *_, w in out]
    if len(out) < 2 or any(a & b for i, a in enumerate(ids) for b in ids[:i]): return []  # 거래와 이름이 일대일로 안 이어지면 그대로 한 단지
    N, F = sum(o[1] for o in out), sum(o[2] for o in out)
    return [(q, n / N, a / F, w) for q, n, a, w in out]


def eased(zn, f0, st):
    """용적률이 완화되는 경우 → (용적률, 임대 비율, 까닭) 또는 None. 2030 정비기본계획(2024-09): 과밀단지는 지금 용적률까지 공공기여 없이 인정하고 법적상한 1.2배까지, 역에서 350m 안은 준주거 종상향 검토. 늘어난 몫의 절반은 임대로 봄"""
    if '제3종' in zn and st <= 350: return 400, .19, '역세권이라 준주거(400%로 계산)로 올리면'
    if '제3종' in zn and f0 > 230: return 360, max(.05, (360 - max(f0, 250)) / 720), '과밀단지 완화로 360%까지 받으면'
    if '제2종' in zn and f0 > 220: return 300, max(.05, (300 - f0) / 600), '과밀단지 완화로 300%까지 받으면'


def run(al, newval):
    """al = value.complexes() 결과(단지별 실거래, pnu 포함), newval(x, y, 세대, 시군구) → {59: 만원, 84: 만원}"""
    from .features import m_per_deg
    Z = [f['properties'] for f in json.loads((OUT / 'zones.geojson').read_text(encoding='utf-8'))['features']]
    ZP = [(shape(f['geometry']).buffer(0), Z[f['properties']['zi']]) for f in json.loads((OUT / 'zonepoly.geojson').read_text(encoding='utf-8'))['features'] if f['properties'].get('zi') is not None]
    big = [(g, p) for g, p in ZP if p.get('c') in (None, '신통기획', '정비사업') or '재건축' in (p.get('t') or '')]
    zt = STRtree([g for g, _ in big])
    listed = defaultdict(set)  # 경계가 없거나 일부만 그려진 재건축 구역도 이름·지번으로 걸러냄: 구 → {이름, 동+지번}
    for p in Z:
        if '재건축' not in (p.get('t') or '') and p.get('c') != '신통기획': continue
        W = {HAN(w) for w in re.split(r'[,(]', p['n'].replace(')', ''))}; D = re.findall(r'([가-힣]+?)\d*가?동', p.get('a') or '')[:1]
        listed[p['gu']] |= W | {d + w for d in D for w in W} | set(re.findall(r'[가-힣]+\d*가?동\d+(?:-\d+)?', re.sub(r'\s', '', p.get('a') or '')))
    by = defaultdict(list)
    for c in al:
        if c.get('pnu'): by[c['pnu']].append(c)
    seed = json.loads((SEED / 'remodel.json').read_text(encoding='utf-8'))['n']
    q = RAW / 'cleanup.json'; allc = list(json.loads(q.read_text(encoding='utf-8')).values()) if q.exists() else []; CL = [v for v in allc if v['k'] == '리모델링']
    for v in allc:  # 정보몽땅에 재건축 등 사업장이 있으면 지도에 구역이 없어도 뺌 (조합설립인가 난 곳을 '정비구역 아님'으로 보여주면 현금청산 위험을 놓침)
        if v['k'] != '리모델링' and not re.search('취소|해산|청산|해제', v['s'] or ''):
            nm = re.sub(r'\s|\(가칭\)', '', v['n']); listed[v['gu']] |= {re.sub(r'\s', '', v['a'] or '')} | {HAN(w) for w in re.findall(r'^(.+?)(?:아파트|주택재건축|재건축|소규모)', nm)}
    G, used, HS = gosi.load(), set(), hsrgst.load(); done, seenp = [], []
    q = RAW / 'stations.json'; ST = json.loads(q.read_text(encoding='utf-8')) if q.exists() else []
    Y, out, skip, got = date.today().year, [], defaultdict(int), set()
    lost, seen = [], []
    from .redev import Locator
    gun = {p10: g for g, p10 in Locator().dong.items()}
    for sgg, p10 in dongs():
        if sgg[:2] != '11': continue  # 분당은 1기 신도시 특별법(용적률이 다름)이라 이 식이 안 맞음
        ps = rd(sgg, f'{p10}_parcels.json') or []
        P = {f['properties'].get('pnu'): shape(f['geometry']) for f in (ps.values() if isinstance(ps, dict) else ps)}
        B = defaultdict(list)
        for b in rd(sgg, f'{p10}_bldgs.json') or []: B[pnu_of(b)].append(b)
        OW = rd(sgg, f'{p10}_owners.json') or {}
        zs, LU = None, rd(sgg, f'{p10}_landuse.json') or {}
        tn = {k: {t['n'] for t in by[k]} for k in B if k in by}
        for ks, nm, y, n, fa, vr in merge(B, P, OW, tn):
          T0 = [t for k in ks for t in by.get(k, [])]; H = [b for k in ks for b in B.get(k, []) if int(num(b.get('hhldCnt'))) >= 10 and num(b.get('grndFlrCnt')) >= 5]
          n0, fa0 = n, fa; S = split(H, T0) if n >= 200 else []
          for si, (nm, a, fr, T) in enumerate(S or [(nm, 1, 1, T0)]):
            n, fa = round(n0 * a), fa0 * fr
            if n < 100 or not 1960 < y <= Y - RM_AGE: continue
            g = unary_union([P[k].buffer(0) for k in ks]); c = g.representative_point(); mx, my = m_per_deg(c.y); ba = g.area * mx * my * fr
            if S: c = Point(c.x + (si - (len(S) - 1) / 2) * .0009, c.y)  # 한 지번이라 자리를 모름: 점만 벌려 놓음
            hit = [big[i][1] for i in zt.query(c, predicate='intersects')]
            gu, dong = gun.get(p10, ('', '')); base = re.sub(r'\d*가?동$', '', dong); jib = {f'{dong}{int(k[11:15])}' + (f'-{int(k[15:19])}' if int(k[15:19]) else '') for k in ks}
            names = {HAN(t['n']) for t in T} | {nm}; names |= {re.sub(r'(?<=\D)\d*(차)?(\d+동).*$|맨션$', '', x) for x in names} | {HAN(re.sub(r'\d+동.*$', '', re.sub(r'\(.*', '', t['n']))) for t in T}; names = {x for x in names if len(x) >= 4 and not x.startswith('주공')} | {base + x for x in names}
            raw = {re.sub(r'\s', '', t['n']) for t in T} | {HAN(t['n']) for t in T} | {nm}
            st = next((s for s in seed if s['gu'] == gu and s.get('dong', dong) == dong and any(re.search(s['m'], x) for x in raw)), None)
            cl = next((v for v in CL if v['gu'] == gu and re.sub(r'\s', '', v['a']) in jib), None)
            hg, gs = official(G, gu, dong, raw, None if S else jib); used |= {(gu, x) for x in hg}
            X = [x for k in ks for x in HS.get((gu, dong, int(k[11:15]), int(k[15:19])), [])]; rp = hsrgst.rebuild(X)
            if rp: done.append((gu, nm, rp[7])); skip['정비구역 안'] += 1; continue  # 재건축 사업시행인가가 이미 난 단지 (소규모재건축 등 정비구역 목록에 없는 것)
            ta = sum(num(b.get('totArea')) for k in ks for b in B.get(k, [])); live = (st and st['k'] in 'rw') or cl or (gs and gs[1] == 'r'); live = 0 if not live else 2 if re.search('허가|승인|착공|공사 중|이주', f"{st and st['s']}{cl and cl['s']}{gs and gs[0]}") else 1; pm = None if S else hsrgst.remodel(X, ta, n0, live)
            if pm: st = dict(st or dict(s='', k='r', d='', u='')); st['n1'] = st.get('n1') or (pm[6] if n < pm[6] < n * 1.25 else None); seenp.append((gu, nm, pm[7], round(pm[5] / ta, 2)))
            if st or cl or gs: got.add(id(st or cl))
            elif n < MIN_HH or y > Y - AGE: continue  # 추진이 확인된 곳은 작거나 덜 오래됐어도 넣음
            out_ = bool(hit or (dong == '압구정동' and y < 1990) or (names | jib) & listed[gu])
            if y < 1990 and any(c in ZONED and j == '1' for q in ks for c, j in LU.get(q, [])): seen.append((gu, nm, y, n, out_))
            if hit or (dong == '압구정동' and y < 1990) or (names | jib) & listed[gu]: skip['정비구역 안'] += 1; lost.append((nm, '구역 안')) if st or cl else 0; continue
            f0 = fa / ba * 100
            if vr > 60 and not .75 < f0 / vr < 1.3: f0 = vr; ba = fa / vr * 100  # 대장에 적힌 용적률이 있으면 그쪽 (딸린 필지가 빠진 단지)
            fl = statistics.median([num(b.get('grndFlrCnt')) for k in ks for b in B.get(k, []) if int(num(b.get('hhldCnt'))) >= 10])
            if not 60 < f0 < 480 or (f0 < 135 and fl >= 10):  # 고층인데 용적률이 너무 낮으면 대장에 동이 빠졌거나 땅이 더 잡힌 것 
                skip['용적률 이상'] += 1; lost.append((nm, f'용적률 {f0:.0f}')) if st or cl else 0; continue
            if not T: skip['최근 거래 없음'] += 1; continue
            ppm = statistics.median([t['pn'] for t in T]); e = ba * f0 / 100 * .8 / n
            if not 25 < e < 200: skip['세대수 이상'] += 1; continue
            if zs is None: zs = [(shape(z['geometry']).buffer(0), z['properties']['uname']) for z in rd(sgg, f'{p10}_zones.json') or [] if z['properties'].get('uname')]
            zn = max(((z.intersection(g).area, u) for z, u in zs if z.intersects(g)), default=(0, ''))[1]
            far = min(next((f for k, f in FAR if k in zn), 300), 400)
            pu = max(round(ba * far / 100 / unit(ba / n)), 1); nv = newval(c.x, c.y, max(pu, n), sgg)
            if not nv: skip['새 아파트 시세 없음'] += 1; continue
            v59, v84 = nv[59], nv[84]; cap = gu in CAPPED; k = CAP_K if cap else 1
            name = statistics.mode([t['n'] for t in T]); price = ppm * e; u = 84 if e >= 66 else 59; val = v84 if u == 84 else v59
            o = dict(n=name, gu=gu, d=dong, x=round(c.x, 6), y=round(c.y, 6), by=y, hh=n, ba=round(ba), f0=round(f0), zn=zn, la=round(ba / n, 1), e=round(e, 1), pr=round(price / 100) * 100, v59=v59, v84=v84, u=u)
            if len(nn := sorted({t['n'] for t in T})) > 1: o['m2'] = nn[:6]  # 한 지번이라 합쳐서 계산한 단지들
            if val / u > 2 * ppm: o['w'] = 1  # 주변 새 아파트가 유난히 비싼 곳(성수 등): 이 단지에 그대로 통할지 불확실
            # 재건축
            raw = feas(ba, far, f0, n, max(pu, 1), round(pu * RENT), v59, v84, ppm, k)[0] if pu > n * 1.02 else -999
            r = min(max(raw, 0), CAP_MAX if cap else 100)
            sale = min(val * .71 * (1.1 if u == 84 else 1), CEIL * (112 if u == 84 else 79) if cap else 9e9)
            sh = sale - price * r / 100
            o['rb'] = dict(r=round(r), raw=round(raw), far=far, pu=pu, sh=round(sh / 100) * 100, g=round((val - price - sh) / 100) * 100, left=max(0, y + RB_AGE - Y)) if raw > -999 else dict(r=None, far=far, pu=pu, left=max(0, y + RB_AGE - Y))
            sd = min((math.hypot((t['x'] - c.x) * mx, (t['y'] - c.y) * my) for t in ST), default=9e9); up = eased(zn, f0, sd)
            if up and up[0] > far:
                p2 = round(ba * up[0] / 100 / unit(ba / n) * (.9 if up[0] == 400 else 1)); b2 = ba * (.9 if up[0] == 400 else 1)  # 종상향은 땅 10% 공공기여
                if p2 > n * 1.02:
                    w2 = feas(b2, up[0], f0 * ba / b2, n, p2, round(p2 * up[1]), v59, v84, ppm, k)[0]; r2 = min(max(w2, 0), CAP_MAX if cap else 100); s2 = sale - price * r2 / 100
                    o['up'] = dict(far=up[0], t=up[2], r=round(r2), pu=p2, sh=round(s2 / 100) * 100, g=round((val - price - s2) / 100) * 100)
            # 리모델링
            s2, e2, v2, m = remodel(ba, f0, n, e, v84, k, f1=(st or {}).get('f1'), n1=(st or {}).get('n1'), gfa=pm[5] if pm and pm[5] < ta * 3 else None)
            o['rm'] = dict(sh=round(s2 / 100) * 100, e=round(e2), v=round(v2 / 100) * 100, g=round((v2 - price - s2) / 100) * 100, m=m)
            pb = sum(P[q].area for q in ks if isinstance(OW.get(q), dict) and OW[q].get('pub')) / max(sum(P[q].area for q in ks), 1e-12)
            if pb > .5: o['pb'] = 1  # 땅 주인이 국가·시·구: 건물만 가진 단지(이촌 시범·중산)이거나 토지대장이 정리 안 된 곳
            if (st or {}).get('f1'): o['rm']['f1'] = st['f1']
            fl = sorted({LUN[c] for q in ks for c, j in LU.get(q, []) if c in LUN and j == '1'})
            if fl: o['lu'] = fl
            sd_ = [st['s'], st['k'], st['d'], st['u'], 0] if st else [f"리모델링 {cl['s'] or '조합'} (정보몽땅)", 'r', '', 'https://cleanup.seoul.go.kr', 1] if cl else None
            if sd_ and not sd_[0]: sd_ = None
            if gs: sd_ = merge_status(sd_, gs, gosi.url(gu, gs[3]))
            if pm:  # 허가가 난 곳: 시 인허가대장이 가장 뒤 단계라 맨 앞에. 착공·공사 중이면 이미 있는 내용 뒤에
                t = f"리모델링 허가(사업계획승인) {pm[7]}, 연면적 {ta / 1e4:.1f}만→{pm[5] / 1e4:.1f}만㎡" + (f', {n}→{pm[6]}세대' if n < pm[6] < n * 1.25 else '')
                sd_ = [t + (f' / {sd_[0]}' if sd_ else ''), 'w' if sd_ and sd_[1] == 'w' else 'r', max(pm[7][:7], (sd_ or ['', '', ''])[2]), hsrgst.PAGE, 1]
            if sd_: o['st'] = sd_
            out.append(o)
    (OUT / 'oldapt.json').write_text(json.dumps(dict(asof=str(date.today()), rb=YR_RB, rm=YR_RM, a=out), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f"  용적률 완화 계산 {sum('up' in o for o in out)}곳, 완화되면 비례율 80% 넘는 곳 {sum('up' in o and o['up']['r'] >= 80 and o['up']['g'] > 0 for o in out)} (지금 기준 {sum((o['rb']['r'] or 0) >= 80 and o['rb']['g'] > 0 for o in out)})")
    R = sorted((o['rb']['r'], o['n']) for o in out if o['rb']['r'] is not None)
    print(f"오래된 아파트 {len(out)}곳 (뺀 까닭 {dict(skip)}) · 재건축 비례율 중위 {R[len(R) // 2][0] if R else None} · 추진 상황 붙은 곳 {sum('st' in o for o in out)}/{len(seed) + len(CL)}", flush=True)
    print(f"  토지이용계획으로 확인: 정비구역·아파트지구 필지의 1990년 전 단지 {len(seen)}곳 중 {sum(s[4] for s in seen)}곳을 이미 걸러냈고, 못 거른 곳 {[s[:4] for s in seen if not s[4]]}", flush=True)
    print('  추진 상황:', [(o['n'], o['st'][0][:22]) for o in out if o.get('st')], flush=True)
    print('  목록에 못 붙인 곳:', [(s['gu'], s['m']) for s in seed if id(s) not in got] + [(v['gu'], v['n'], v['a']) for v in CL if id(v) not in got], '· 추진 중인데 계산에서 빠진 곳:', lost, flush=True)
    print(f"  주택인허가: 리모델링 허가 {len(seenp)}곳 {seenp} · 재건축 인가가 나서 뺀 곳 {done}", flush=True)
    print(f"  구청 공고로 확인된 곳 {sum(len(o.get('st', [])) > 4 and o['st'][4] == 1 for o in out)} · 공고에는 있는데 못 붙인 이름:", [(g, n, gosi.status(L)[0], gosi.status(L)[2]) for g, m in G.items() for n, L in m.items() if (g, n) not in used and gosi.status(L)], flush=True)
    return out


def check(al, newval):
    """완공된 리모델링 단지로 확인: 실거래 ÷ 우리 추정 새 아파트 시세, 더샵둔촌포레 분담금"""
    for nm in ('잠실더샵루벤', '더샵둔촌포레', '개포더샵트리에', '청담아이파크', '래미안청담로이뷰', '래미안하이스턴', '밤섬쌍용예가', '이촌르엘', '청계더플래티넘', '송파더플래티넘'):
        for c in al:
            if nm in c['n'].replace(' ', ''):
                v = newval(c['x'], c['y'], c['hh'] or 300, c['sgg'], c)
                print('  리모델링 완공:', c['n'], c['by'], c['hh'], {b: x[2] for b, x in c['last'].items()}, '새 아파트 추정', v, flush=True)
    s = remodel(30050, 174, 498, 84, 170000, cost=669 / 3.3058, f1=243, n1=572)
    print(f'  더샵둔촌포레 식 확인: 분담금 {s[0] / 1e4:.1f}억 (실제 약 2.6억) · 전용 {s[1]:.0f}㎡ (실제 84→93~95) · 늘린 세대 {s[3]} (실제 74)', flush=True)
    s = remodel(6000, 397, 240, 80, 364700, k=CAP_K, cost=1137 / 3.3058, gfa=50000)
    print(f'  청담건영 식 확인: 분담금 {s[0] / 1e4:.1f}억 (보도 평균 약 5.7억) · 늘린 세대 {s[3]} (실제 22)', flush=True)
    s = remodel(37250, 230, 653, 105, 330000, k=CAP_K, cost=853 / 3.3058, gfa=178216, n1=750)
    print(f'  이촌현대 식 확인: 분담금 {s[0] / 1e4:.1f}억 (보도 83㎡ 약 3억, 139㎡ 약 6억) · 늘린 세대 {s[3]} (실제 97)', flush=True)
